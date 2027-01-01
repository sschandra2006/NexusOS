#![forbid(unsafe_code)]

use nexus_infer::{handle_infer_op, InferEpoch, InferOp};
use std::io::{self, BufRead, Write};

fn main() {
    let epoch = InferEpoch::default();
    let stdin = io::stdin();
    let mut stdout = io::stdout();

    for line in stdin.lock().lines() {
        let Ok(raw) = line else { break };
        if raw.trim().is_empty() {
            continue;
        }
        let resp = match serde_json::from_str::<InferOp>(&raw) {
            Ok(op) => handle_infer_op(op, &epoch),
            Err(err) => {
                let err_json = serde_json::json!({
                    "ok": false,
                    "error": format!("invalid_op: {err}")
                });
                let _ = writeln!(stdout, "{err_json}");
                let _ = stdout.flush();
                continue;
            }
        };
        if let Ok(json) = serde_json::to_string(&resp) {
            let _ = writeln!(stdout, "{json}");
            let _ = stdout.flush();
        }
    }
}
