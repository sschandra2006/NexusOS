#![forbid(unsafe_code)]

//! NexusOS Native Inference Control Core (`nexus-infer`, Rust).
//!
//! Zero-`unsafe`, zero-C-dependency control layer designed to sit right next to
//! `crates/nexus-desktop` and `crates/nexus-policy`:
//! - Deterministic **GBNF grammar compilers** for NexusOS JSON contracts
//!   (`action_classifier`, `youtube_graph`, `desktop_action`).
//! - **KV-prefix canonicalizer** ensuring static instructions always precede
//!   dynamic per-turn state (maximizing prefix cache hits in `llama.cpp`/Ollama).
//! - **4 GB RTX 3050 (sm_86) VRAM budget estimator** computing exact `q8_0` and
//!   asymmetric `q4_0 + q8_0` KV cache footprints before spawning inference.
//! - **Monotonic `InferEpoch`** abort guard matching `nexus-desktop::ExecutionEpoch`.
//!
//! Note: In-process GPU decoding (`llama-cpp-2` + `llguidance`) is feature-gated
//! behind `native-llama` because MSVC (`cl.exe`) and CUDA Toolkit (`nvcc`) are
//! optional build prerequisites.

use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicU64, Ordering};

pub const RTX_3050_VRAM_MIB: u64 = 4096;
pub const SAFETY_HEADROOM_MIB: u64 = 512;

#[derive(Debug)]
pub struct InferEpoch(AtomicU64);

impl Default for InferEpoch {
    fn default() -> Self {
        Self(AtomicU64::new(1))
    }
}

impl InferEpoch {
    pub fn current(&self) -> u64 {
        self.0.load(Ordering::Acquire)
    }

    pub fn revoke(&self) -> u64 {
        self.0.fetch_add(1, Ordering::SeqCst) + 1
    }

    pub fn is_valid(&self, proposed: u64) -> bool {
        self.current() == proposed
    }
}

/// Conservative token estimator (~4 UTF-8 chars per token).
pub fn estimate_tokens(text: &str) -> usize {
    if text.is_empty() {
        return 0;
    }
    text.chars().count().div_ceil(4).max(1)
}

/// Canonicalize a prompt so static rules ALWAYS precede dynamic per-turn context.
pub fn canonicalize_kv_prefix(static_rules: &str, dynamic_fields: &[(&str, &str)]) -> (String, usize) {
    let prefix = static_rules.trim_end();
    let prefix_tokens = estimate_tokens(prefix);
    let mut out = String::from(prefix);
    if !out.is_empty() {
        out.push('\n');
    }
    for (label, value) in dynamic_fields {
        let v = value.trim();
        if v.is_empty() {
            continue;
        }
        out.push_str(label);
        out.push_str(": ");
        out.push_str(v);
        out.push('\n');
    }
    (out.trim_end().to_string(), prefix_tokens)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VramBudgetReport {
    pub fits: bool,
    pub gpu_budget_mib: u64,
    pub headroom_mib: u64,
    pub weights_mib: f64,
    pub kv_cache_mib: f64,
    pub compute_buffer_mib: f64,
    pub total_estimated_mib: f64,
    pub remaining_mib: f64,
    pub kv_scheme: String,
}

fn bytes_per_kv_elem(dtype: &str) -> f64 {
    match dtype.to_ascii_lowercase().as_str() {
        "q4_0" => 18.0 / 32.0,
        "q8_0" => 34.0 / 32.0,
        "f16" | "fp16" => 2.0,
        "f32" | "fp32" => 4.0,
        _ => 34.0 / 32.0,
    }
}

/// Compute exact KV cache + total VRAM footprint for any GQA transformer.
pub fn check_vram_budget(
    weights_mib: f64,
    num_layers: u64,
    num_kv_heads: u64,
    head_dim: u64,
    num_ctx: u64,
    cache_k: &str,
    cache_v: &str,
    gpu_budget_mib: u64,
) -> VramBudgetReport {
    let elems_per_matrix = (num_layers * num_kv_heads * head_dim * num_ctx) as f64;
    let k_bytes = elems_per_matrix * bytes_per_kv_elem(cache_k);
    let v_bytes = elems_per_matrix * bytes_per_kv_elem(cache_v);
    let kv_cache_mib = (k_bytes + v_bytes) / (1024.0 * 1024.0);
    // Conservative transient CUDA compute/activation buffer for `-b 512 -ub 256`
    let compute_buffer_mib = 180.0;
    let total_estimated_mib = weights_mib + kv_cache_mib + compute_buffer_mib;
    let usable = gpu_budget_mib.saturating_sub(SAFETY_HEADROOM_MIB) as f64;
    let remaining_mib = usable - total_estimated_mib;

    VramBudgetReport {
        fits: remaining_mib >= 0.0,
        gpu_budget_mib,
        headroom_mib: SAFETY_HEADROOM_MIB,
        weights_mib: (weights_mib * 10.0).round() / 10.0,
        kv_cache_mib: (kv_cache_mib * 10.0).round() / 10.0,
        compute_buffer_mib,
        total_estimated_mib: (total_estimated_mib * 10.0).round() / 10.0,
        remaining_mib: (remaining_mib * 10.0).round() / 10.0,
        kv_scheme: format!("k={cache_k},v={cache_v}"),
    }
}

fn gbnf_enum_rule(items: &[String]) -> String {
    let mut cleaned: Vec<String> = items
        .iter()
        .map(|s| s.trim().to_ascii_lowercase().replace('"', ""))
        .filter(|s| !s.is_empty())
        .collect();
    cleaned.sort();
    cleaned.dedup();
    if cleaned.is_empty() {
        return "str".to_string();
    }
    cleaned
        .into_iter()
        .map(|s| format!("\"\\\"{s}\\\"\""))
        .collect::<Vec<_>>()
        .join(" | ")
}

/// Deterministic GBNF grammar for NexusOS `classify_action_with_ollama`.
pub fn compile_action_classifier_gbnf(safe_apps: &[String], safe_hotkeys: &[String]) -> String {
    let app_alt = gbnf_enum_rule(safe_apps);
    let hk_alt = gbnf_enum_rule(safe_hotkeys);
    format!(
        r#"root ::= open-url | open-app | open-desktop | uia-click | hotkey | clarify | none
open-url ::= "{{\"kind\":\"open_url\",\"url\":\"" url "\",\"label\":\"" text "\"}}"
open-app ::= "{{\"kind\":\"open_app\",\"app\":" app-enum ",\"label\":\"" text "\"}}"
open-desktop ::= "{{\"kind\":\"open_desktop_app\",\"app\":\"" text "\",\"label\":\"" text "\"}}"
uia-click ::= "{{\"kind\":\"uia_click\",\"label\":\"" text "\"}}"
hotkey ::= "{{\"kind\":\"hotkey\",\"hotkey\":" hk-enum "}}"
clarify ::= "{{\"kind\":\"clarify\",\"message\":\"" text "\"}}"
none ::= "{{\"kind\":\"none\"}}"
app-enum ::= {app_alt}
hk-enum ::= {hk_alt}
url ::= "http" "s"? "://" [^"\\\r\n]{{1,480}}
text ::= [^"\\\r\n]{{1,120}}
str ::= "\"" text "\""
"#
    )
}

/// Deterministic GBNF grammar for NexusOS YouTube step-graph planner.
pub fn compile_youtube_graph_gbnf() -> String {
    r#"root ::= "{\"steps\":[" step ("," step){0,5} "]}"
step ::= "{\"node\":" node-enum ",\"label\":\"" text "\"" opt-field* "}"
node-enum ::= "\"navigate\"" | "\"click_channel\"" | "\"click_tab\"" | "\"click_video\"" | "\"verify_video\"" | "\"verify_url\""
opt-field ::= ",\"" ("url" | "query" | "tab_name" | "hint" | "contains") "\":\"" text "\""
text ::= [^"\\\r\n]{1,120}
"#
    .to_string()
}

/// Deterministic GBNF grammar for Skydive/DeskDive-style `DesktopAction`.
pub fn compile_desktop_action_gbnf() -> String {
    r#"root ::= "{\"action\":" act-enum ",\"target\":\"" text "\",\"expected_change\":\"" text "\",\"reason\":\"" text "\"" extra* "}"
act-enum ::= "\"click\"" | "\"type_text\"" | "\"scroll\"" | "\"hotkey\"" | "\"wait\"" | "\"done\"" | "\"ask_user\""
extra ::= ",\"text\":\"" text "\"" | ",\"delta\":" int | ",\"x\":" unit | ",\"y\":" unit
unit ::= "0" ("." [0-9]{1,4})? | "1" (".0")?
int ::= "-"? ("10" | [0-9])
text ::= [^"\\\r\n]{1,120}
"#
    .to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum InferOp {
    Ping,
    RevokeEpoch,
    CheckEpoch {
        epoch: u64,
    },
    BudgetCheck {
        weights_mib: f64,
        num_layers: u64,
        num_kv_heads: u64,
        head_dim: u64,
        num_ctx: u64,
        #[serde(default = "default_cache_k")]
        cache_k: String,
        #[serde(default = "default_cache_v")]
        cache_v: String,
        #[serde(default = "default_gpu_mib")]
        gpu_budget_mib: u64,
    },
    CompileGbnf {
        schema: String,
        #[serde(default)]
        safe_apps: Vec<String>,
        #[serde(default)]
        safe_hotkeys: Vec<String>,
    },
    CanonicalizePrefix {
        static_rules: String,
        dynamic_fields: Vec<(String, String)>,
    },
}

fn default_cache_k() -> String {
    "q4_0".to_string()
}
fn default_cache_v() -> String {
    "q8_0".to_string()
}
fn default_gpu_mib() -> u64 {
    RTX_3050_VRAM_MIB
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InferResponse {
    pub ok: bool,
    pub epoch: u64,
    pub engine: &'static str,
    pub native_llama_enabled: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gbnf: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub budget: Option<VramBudgetReport>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub prompt: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub prefix_tokens: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

pub fn handle_infer_op(op: InferOp, epoch: &InferEpoch) -> InferResponse {
    let base = |ok: bool| InferResponse {
        ok,
        epoch: epoch.current(),
        engine: "nexus-infer-rust",
        native_llama_enabled: cfg!(feature = "native-llama"),
        gbnf: None,
        budget: None,
        prompt: None,
        prefix_tokens: None,
        error: None,
    };

    match op {
        InferOp::Ping => base(true),
        InferOp::RevokeEpoch => {
            epoch.revoke();
            base(true)
        }
        InferOp::CheckEpoch { epoch: proposed } => base(epoch.is_valid(proposed)),
        InferOp::BudgetCheck {
            weights_mib,
            num_layers,
            num_kv_heads,
            head_dim,
            num_ctx,
            cache_k,
            cache_v,
            gpu_budget_mib,
        } => {
            let report = check_vram_budget(
                weights_mib,
                num_layers,
                num_kv_heads,
                head_dim,
                num_ctx,
                &cache_k,
                &cache_v,
                gpu_budget_mib,
            );
            let mut r = base(report.fits);
            r.budget = Some(report);
            r
        }
        InferOp::CompileGbnf {
            schema,
            safe_apps,
            safe_hotkeys,
        } => {
            let mut r = base(true);
            match schema.as_str() {
                "action_classifier" => r.gbnf = Some(compile_action_classifier_gbnf(&safe_apps, &safe_hotkeys)),
                "youtube_graph" => r.gbnf = Some(compile_youtube_graph_gbnf()),
                "desktop_action" => r.gbnf = Some(compile_desktop_action_gbnf()),
                other => {
                    r.ok = false;
                    r.error = Some(format!("Unknown schema '{other}'"));
                }
            }
            r
        }
        InferOp::CanonicalizePrefix {
            static_rules,
            dynamic_fields,
        } => {
            let refs: Vec<(&str, &str)> = dynamic_fields
                .iter()
                .map(|(k, v)| (k.as_str(), v.as_str()))
                .collect();
            let (prompt, prefix_tokens) = canonicalize_kv_prefix(&static_rules, &refs);
            let mut r = base(true);
            r.prompt = Some(prompt);
            r.prefix_tokens = Some(prefix_tokens);
            r
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn qwen25_3b_and_large_kv_budget_on_rtx_3050() {
        let q25 = check_vram_budget(1834.8, 36, 2, 128, 2048, "q4_0", "q8_0", 4096);
        assert!(q25.fits);
        assert!(q25.kv_cache_mib < 30.0); // ~29.2 MiB asymmetric K=q4_0, V=q8_0
        assert!(q25.remaining_mib > 1500.0);

        let q3 = check_vram_budget(2375.9, 36, 8, 128, 2048, "q4_0", "q8_0", 4096);
        assert!(q3.fits);
        assert!(q3.kv_cache_mib > q25.kv_cache_mib * 3.9);

        let q3_32k = check_vram_budget(2375.9, 36, 8, 128, 32768, "f16", "f16", 4096);
        assert!(!q3_32k.fits);
    }

    #[test]
    fn gbnf_compilers_produce_valid_rules() {
        let cls = compile_action_classifier_gbnf(
            &["notepad".into(), "calc".into()],
            &["ctrl+s".into(), "ctrl+l".into()],
        );
        assert!(cls.contains("open_desktop_app"));
        assert!(cls.contains("ctrl+s"));
        assert!(cls.contains("notepad"));

        let yt = compile_youtube_graph_gbnf();
        assert!(yt.contains("click_channel"));
        assert!(yt.contains("{0,5}"));

        let desk = compile_desktop_action_gbnf();
        assert!(desk.contains("expected_change"));
        assert!(desk.contains("ask_user"));
    }

    #[test]
    fn prefix_canonicalizer_keeps_static_prefix_byte_identical() {
        let rules = "RULES: Output strict JSON only. Allowed kinds: open_url, open_app, none.";
        let (p1, t1) = canonicalize_kv_prefix(rules, &[("Window", "VS Code"), ("Command", "open git")]);
        let (p2, t2) = canonicalize_kv_prefix(rules, &[("Window", "Notepad"), ("Command", "save file")]);
        assert_eq!(t1, t2);
        assert!(p1.starts_with(rules));
        assert!(p2.starts_with(rules));
        assert_ne!(p1, p2);
    }

    #[test]
    fn infer_epoch_revocation_blocks_stale_ops() {
        let epoch = InferEpoch::default();
        let e0 = epoch.current();
        assert!(handle_infer_op(InferOp::CheckEpoch { epoch: e0 }, &epoch).ok);
        let rev = handle_infer_op(InferOp::RevokeEpoch, &epoch);
        assert!(rev.ok && rev.epoch == e0 + 1);
        assert!(!handle_infer_op(InferOp::CheckEpoch { epoch: e0 }, &epoch).ok);
        assert!(handle_infer_op(InferOp::CheckEpoch { epoch: e0 + 1 }, &epoch).ok);
    }
}
