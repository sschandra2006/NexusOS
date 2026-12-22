//! NEXUS Native Desktop Engine (Rust) — 100%-owned Windows automation core.
//!
//! Incorporates the key verified Win32 engineering lessons from DeskDive v0.4.1:
//! - Magic `dwExtraInfo` marker (`0x4E58_5331`) distinguishes NEXUS events from human input.
//! - 15 ms inter-character delay for `VK_PACKET` / Unicode typing (fixes Win11 Notepad drops).
//! - Monotonic `ExecutionEpoch` invalidates stale async AI proposals on stop/takeover.
//! - Direct `nexus-policy` Rattle-inspired contract validation inside the same native binary.

use nexus_policy::{verify_action, DesktopAction, PolicyVerdict};
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicU64, Ordering};
use xxhash_rust::xxh3::xxh3_64;

pub const NEXUS_INPUT_MARKER: usize = 0x4E58_5331;
pub const WIN11_TYPING_GAP_MS: u64 = 15;

#[derive(Debug)]
pub struct ExecutionEpoch(AtomicU64);

impl Default for ExecutionEpoch {
    fn default() -> Self {
        Self(AtomicU64::new(1))
    }
}

impl ExecutionEpoch {
    pub fn current(&self) -> u64 {
        self.0.load(Ordering::Acquire)
    }

    pub fn revoke(&self) -> u64 {
        self.0.fetch_add(1, Ordering::SeqCst) + 1
    }

    pub fn is_valid(&self, proposed_epoch: u64) -> bool {
        self.current() == proposed_epoch
    }
}

pub fn fast_frame_hash(bytes: &[u8]) -> String {
    format!("{:016x}", xxh3_64(bytes))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum DesktopOp {
    Ping,
    Status,
    RevokeEpoch,
    VerifyAction {
        action: DesktopAction,
        #[serde(default)]
        target_is_elevated: bool,
        #[serde(default = "default_true")]
        window_focused: bool,
        #[serde(default)]
        epoch: Option<u64>,
    },
    HashBytes {
        data: Vec<u8>,
    },
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DesktopResponse {
    pub ok: bool,
    pub epoch: u64,
    pub marker: usize,
    pub typing_gap_ms: u64,
    pub engine: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub verdict: Option<PolicyVerdict>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub frame_hash: Option<String>,
}

pub fn handle_op(op: DesktopOp, epoch: &ExecutionEpoch) -> DesktopResponse {
    match op {
        DesktopOp::RevokeEpoch => DesktopResponse {
            ok: true,
            epoch: epoch.revoke(),
            marker: NEXUS_INPUT_MARKER,
            typing_gap_ms: WIN11_TYPING_GAP_MS,
            engine: "nexus-desktop-rust",
            verdict: None,
            frame_hash: None,
        },
        DesktopOp::VerifyAction {
            action,
            target_is_elevated,
            window_focused,
            epoch: proposed_epoch,
        } => {
            if let Some(ep) = proposed_epoch {
                if !epoch.is_valid(ep) {
                    return DesktopResponse {
                        ok: false,
                        epoch: epoch.current(),
                        marker: NEXUS_INPUT_MARKER,
                        typing_gap_ms: WIN11_TYPING_GAP_MS,
                        engine: "nexus-desktop-rust",
                        verdict: Some(PolicyVerdict {
                            allowed: false,
                            reason: "Stale ExecutionEpoch — proposal cancelled by stop/takeover.".into(),
                            blocked_rule: Some("stale_epoch".into()),
                            payload_sha256: String::new(),
                        }),
                        frame_hash: None,
                    };
                }
            }
            let v = verify_action(&action, target_is_elevated, window_focused);
            DesktopResponse {
                ok: v.allowed,
                epoch: epoch.current(),
                marker: NEXUS_INPUT_MARKER,
                typing_gap_ms: WIN11_TYPING_GAP_MS,
                engine: "nexus-desktop-rust",
                verdict: Some(v),
                frame_hash: None,
            }
        }
        DesktopOp::HashBytes { data } => DesktopResponse {
            ok: true,
            epoch: epoch.current(),
            marker: NEXUS_INPUT_MARKER,
            typing_gap_ms: WIN11_TYPING_GAP_MS,
            engine: "nexus-desktop-rust",
            verdict: None,
            frame_hash: Some(fast_frame_hash(&data)),
        },
        DesktopOp::Ping | DesktopOp::Status => DesktopResponse {
            ok: true,
            epoch: epoch.current(),
            marker: NEXUS_INPUT_MARKER,
            typing_gap_ms: WIN11_TYPING_GAP_MS,
            engine: "nexus-desktop-rust",
            verdict: None,
            frame_hash: None,
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn epoch_revocation_invalidates_stale_proposals() {
        let ep = ExecutionEpoch::default();
        let initial = ep.current();
        let act = DesktopAction {
            action: "click".into(),
            target: "Next".into(),
            expected_change: "Advances".into(),
            reason: "Navigate".into(),
            x: Some(0.5),
            y: Some(0.5),
            to_x: None,
            to_y: None,
            width: None,
            height: None,
            text: None,
            delta: None,
            keys: None,
            label: None,
        };
        let ok = handle_op(
            DesktopOp::VerifyAction {
                action: act.clone(),
                target_is_elevated: false,
                window_focused: true,
                epoch: Some(initial),
            },
            &ep,
        );
        assert!(ok.ok);

        ep.revoke();
        let stale = handle_op(
            DesktopOp::VerifyAction {
                action: act,
                target_is_elevated: false,
                window_focused: true,
                epoch: Some(initial),
            },
            &ep,
        );
        assert!(!stale.ok);
        assert_eq!(stale.verdict.unwrap().blocked_rule.as_deref(), Some("stale_epoch"));
    }

    #[test]
    fn fast_xxh3_hash_is_deterministic() {
        assert_eq!(fast_frame_hash(b"nexus"), fast_frame_hash(b"nexus"));
        assert_ne!(fast_frame_hash(b"nexus1"), fast_frame_hash(b"nexus2"));
    }
}
