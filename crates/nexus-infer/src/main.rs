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
        let op = serde_json::from_str::<InferOp>(&raw).unwrap_or(InferOp::Ping);
        let resp = handle_infer_op(op, &epoch);
        if let Ok(json) = serde_json::to_string(&resp) {
            let _ = writeln!(stdout, "{json}");
            let _ = stdout.flush();
        }
    }
}
