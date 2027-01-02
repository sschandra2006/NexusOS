#include <jni.h>
#include <android/log.h>
#include <atomic>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include "llama.h"

#define LOG_TAG "NexusLlamaJNI"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)

namespace {
std::mutex g_mutex;
llama_model* g_model = nullptr;
llama_context* g_ctx = nullptr;
const llama_vocab* g_vocab = nullptr;
int32_t g_n_ctx = 1024;
std::atomic<bool> g_stop_requested{false};

void free_locked() {
    if (g_ctx != nullptr) {
        llama_free(g_ctx);
        g_ctx = nullptr;
    }
    if (g_model != nullptr) {
        llama_model_free(g_model);
        g_model = nullptr;
    }
    g_vocab = nullptr;
}

std::string build_chatml_prompt(const std::string& sys, const std::string& user) {
    // Qwen3 non-thinking ChatML prompt matching R4 training format.
    std::string out;
    out.reserve(sys.size() + user.size() + 128);
    if (!sys.empty()) {
        out += "<|im_start|>system\n" + sys + "<|im_end|>\n";
    }
    out += "<|im_start|>user\n" + user + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n";
    return out;
}

std::string token_to_str(const llama_vocab* vocab, llama_token tok) {
    char buf[256];
    int32_t n = llama_token_to_piece(vocab, tok, buf, static_cast<int32_t>(sizeof(buf)), 0, true);
    if (n < 0) {
        std::string big(static_cast<size_t>(-n), '\0');
        int32_t n2 = llama_token_to_piece(vocab, tok, big.data(), -n, 0, true);
        if (n2 > 0) {
            big.resize(static_cast<size_t>(n2));
            return big;
        }
        return "";
    }
    return std::string(buf, static_cast<size_t>(n));
}

bool decode_tokens(llama_context* ctx, const std::vector<llama_token>& toks, int32_t pos_start) {
    if (toks.empty()) return true;
    const int32_t n_tok = static_cast<int32_t>(toks.size());
    llama_batch batch = llama_batch_init(n_tok, 0, 1);
    for (int32_t i = 0; i < n_tok; ++i) {
        batch.token[i] = toks[static_cast<size_t>(i)];
        batch.pos[i] = pos_start + i;
        batch.n_seq_id[i] = 1;
        batch.seq_id[i][0] = 0;
        batch.logits[i] = (i == n_tok - 1) ? 1 : 0;
    }
    batch.n_tokens = n_tok;
    int rc = llama_decode(ctx, batch);
    llama_batch_free(batch);
    return rc == 0;
}
} // namespace

extern "C" {

JNIEXPORT jboolean JNICALL
Java_org_nexusos_mobile_LlamaEnginePlugin_nativeLoad(
    JNIEnv* env,
    jobject /* thiz */,
    jstring model_path_j,
    jint n_ctx,
    jint n_threads
) {
    std::lock_guard<std::mutex> lock(g_mutex);
    const char* raw_path = env->GetStringUTFChars(model_path_j, nullptr);
    if (!raw_path) return JNI_FALSE;
    std::string model_path(raw_path);
    env->ReleaseStringUTFChars(model_path_j, raw_path);

    free_locked();
    llama_backend_init();

    llama_model_params mparams = llama_model_default_params();
    mparams.n_gpu_layers = 0; // CPU ARM64 reliable everywhere
    g_model = llama_model_load_from_file(model_path.c_str(), mparams);
    if (!g_model) {
        LOGE("Failed to load model: %s", model_path.c_str());
        return JNI_FALSE;
    }
    g_vocab = llama_model_get_vocab(g_model);

    llama_context_params cparams = llama_context_default_params();
    g_n_ctx = (n_ctx >= 512 && n_ctx <= 4096) ? static_cast<int32_t>(n_ctx) : 1024;
    cparams.n_ctx = static_cast<uint32_t>(g_n_ctx);
    cparams.n_batch = 256;
    int32_t threads = (n_threads >= 1 && n_threads <= 8) ? static_cast<int32_t>(n_threads) : 4;
    cparams.n_threads = threads;
    cparams.n_threads_batch = threads;

    g_ctx = llama_init_from_model(g_model, cparams);
    if (!g_ctx) {
        LOGE("Failed to initialize llama context");
        free_locked();
        return JNI_FALSE;
    }
    LOGI("Loaded model %s (n_ctx=%d, n_threads=%d)", model_path.c_str(), g_n_ctx, threads);
    return JNI_TRUE;
}

JNIEXPORT jstring JNICALL
Java_org_nexusos_mobile_LlamaEnginePlugin_nativeGenerate(
    JNIEnv* env,
    jobject /* thiz */,
    jstring system_prompt_j,
    jstring user_prompt_j,
    jfloat temperature,
    jfloat repeat_penalty,
    jint max_tokens
) {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!g_ctx || !g_model || !g_vocab) {
        return env->NewStringUTF("");
    }
    g_stop_requested.store(false);

    const char* sys_c = env->GetStringUTFChars(system_prompt_j, nullptr);
    const char* usr_c = env->GetStringUTFChars(user_prompt_j, nullptr);
    std::string sys_s(sys_c ? sys_c : "");
    std::string usr_s(usr_c ? usr_c : "");
    if (sys_c) env->ReleaseStringUTFChars(system_prompt_j, sys_c);
    if (usr_c) env->ReleaseStringUTFChars(user_prompt_j, usr_c);

    std::string prompt = build_chatml_prompt(sys_s, usr_s);
    int32_t est = static_cast<int32_t>(prompt.size()) + 16;
    std::vector<llama_token> prompt_toks(static_cast<size_t>(est));
    int32_t n_prompt = llama_tokenize(
        g_vocab,
        prompt.c_str(),
        static_cast<int32_t>(prompt.size()),
        prompt_toks.data(),
        est,
        true,
        true
    );
    if (n_prompt < 0) {
        prompt_toks.resize(static_cast<size_t>(-n_prompt));
        n_prompt = llama_tokenize(
            g_vocab,
            prompt.c_str(),
            static_cast<int32_t>(prompt.size()),
            prompt_toks.data(),
            -n_prompt,
            true,
            true
        );
    }
    if (n_prompt <= 0) {
        return env->NewStringUTF("");
    }
    prompt_toks.resize(static_cast<size_t>(n_prompt));

    int32_t max_new = (max_tokens >= 8 && max_tokens <= 512) ? static_cast<int32_t>(max_tokens) : 160;
    if (n_prompt + max_new >= g_n_ctx) {
        int32_t keep = g_n_ctx - max_new - 8;
        if (keep < 32) return env->NewStringUTF("");
        prompt_toks.erase(prompt_toks.begin(), prompt_toks.end() - keep);
        n_prompt = static_cast<int32_t>(prompt_toks.size());
    }

    llama_memory_clear(llama_get_memory(g_ctx), true);
    if (!decode_tokens(g_ctx, prompt_toks, 0)) {
        LOGE("Prompt decode failed");
        return env->NewStringUTF("");
    }

    llama_sampler_chain_params sparams = llama_sampler_chain_default_params();
    llama_sampler* smpl = llama_sampler_chain_init(sparams);
    const float rp = (repeat_penalty >= 1.0f && repeat_penalty <= 1.5f) ? repeat_penalty : 1.1f;
    llama_sampler_chain_add(smpl, llama_sampler_init_penalties(llama_vocab_n_tokens(g_vocab), 64, rp, 0.0f, 0.0f));
    if (temperature <= 0.01f) {
        llama_sampler_chain_add(smpl, llama_sampler_init_greedy());
    } else {
        llama_sampler_chain_add(smpl, llama_sampler_init_temp(temperature));
        llama_sampler_chain_add(smpl, llama_sampler_init_dist(42));
    }

    std::string output;
    llama_token prev_tok = -1;
    int repeat_run = 0;
    int32_t cur_pos = n_prompt;

    for (int32_t i = 0; i < max_new; ++i) {
        if (g_stop_requested.load()) break;
        llama_token tok = llama_sampler_sample(smpl, g_ctx, -1);
        llama_sampler_accept(smpl, tok);

        if (llama_vocab_is_eog(g_vocab, tok)) break;
        std::string piece = token_to_str(g_vocab, tok);
        if (piece == "<|im_end|>" || piece == "<|endoftext|>") break;

        // 4x identical-token circuit breaker (prevents tiny-model loop spam)
        if (tok == prev_tok) {
            repeat_run += 1;
            if (repeat_run >= 4) break;
        } else {
            prev_tok = tok;
            repeat_run = 0;
        }

        output += piece;
        if (output.find("<|im_end|>") != std::string::npos) {
            output = output.substr(0, output.find("<|im_end|>"));
            break;
        }

        std::vector<llama_token> single{tok};
        if (!decode_tokens(g_ctx, single, cur_pos)) break;
        cur_pos += 1;
    }

    llama_sampler_free(smpl);
    return env->NewStringUTF(output.c_str());
}

JNIEXPORT void JNICALL
Java_org_nexusos_mobile_LlamaEnginePlugin_nativeStop(JNIEnv* /* env */, jobject /* thiz */) {
    g_stop_requested.store(true);
}

JNIEXPORT void JNICALL
Java_org_nexusos_mobile_LlamaEnginePlugin_nativeFree(JNIEnv* /* env */, jobject /* thiz */) {
    std::lock_guard<std::mutex> lock(g_mutex);
    free_locked();
}

} // extern "C"
