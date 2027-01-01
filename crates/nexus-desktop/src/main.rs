use nexus_desktop::{handle_op, DesktopOp, ExecutionEpoch};
use std::io::{self, BufRead, Write};

fn main() {
    let epoch = ExecutionEpoch::default();
    let stdin = io::stdin();
    let mut stdout = io::stdout();

    for line in stdin.lock().lines() {
        let Ok(raw) = line else { break };
        if raw.trim().is_empty() {
            continue;
        }
        let resp = match serde_json::from_str::<DesktopOp>(&raw) {
            Ok(op) => handle_op(op, &epoch),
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
