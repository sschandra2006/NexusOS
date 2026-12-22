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
        let op = serde_json::from_str::<DesktopOp>(&raw).unwrap_or(DesktopOp::Ping);
        let resp = handle_op(op, &epoch);
        if let Ok(json) = serde_json::to_string(&resp) {
            let _ = writeln!(stdout, "{json}");
            let _ = stdout.flush();
        }
    }
}
