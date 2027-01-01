#![forbid(unsafe_code)]

//! NexusOS Policy Gate — Rattle-inspired `requires` / `ensures` contract verification in safe Rust.
//!
//! Validates every single-step desktop action against:
//! - Strict schema allowlist (`click`, `type_text`, `scroll`, `wait`, `done`, `ask_user`)
//! - Bounded parameters (normalized [0.0, 1.0] coordinates, max text length, bounded scroll delta)
//! - Hard safety blocklist (passwords, OTP/2FA, payments, deletion, shell escalation, UAC/elevated)
//! - DPI-aware multi-monitor coordinate transforms
//! - Approval hash / frame SHA-256 / expiry binding

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const MAX_TEXT_LEN: usize = 500;
pub const MAX_SCROLL_DELTA: i32 = 10;

pub const BLOCKED_KEYWORDS: &[&str] = &[
    "password",
    "passcode",
    "one-time code",
    "2fa",
    "otp",
    "credit card",
    "cvv",
    "bank account",
    "wire transfer",
    "uac",
    "administrator",
    "rm -rf",
    "format c:",
    "delete account",
    "revoke access",
    "powershell -enc",
    "cmd /c del",
    "sudo ",
    "schtasks",
    "disable defender",
    "regedit",
    "net user",
];

pub const SAFE_HOTKEYS: &[&str] = &[
    "ctrl+c",
    "ctrl+v",
    "ctrl+x",
    "ctrl+z",
    "ctrl+y",
    "ctrl+a",
    "ctrl+f",
    "ctrl+s",
    "ctrl+l",
    "ctrl+r",
    "ctrl+t",
    "ctrl+w",
    "ctrl+p",
    "ctrl+d",
    "ctrl+b",
    "ctrl+m",
    "ctrl+=",
    "ctrl+-",
    "ctrl+0",
    "ctrl+shift+r",
    "ctrl+shift+i",
    "ctrl+shift+t",
    "ctrl+tab",
    "ctrl+shift+tab",
    "alt+tab",
    "alt+left",
    "alt+right",
    "enter",
    "escape",
    "esc",
    "tab",
    "backspace",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "pageup",
    "pagedown",
];

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct DesktopAction {
    pub action: String,
    pub target: String,
    pub expected_change: String,
    pub reason: String,
    #[serde(default)]
    pub x: Option<f64>,
    #[serde(default)]
    pub y: Option<f64>,
    #[serde(default)]
    pub to_x: Option<f64>,
    #[serde(default)]
    pub to_y: Option<f64>,
    #[serde(default)]
    pub width: Option<f64>,
    #[serde(default)]
    pub height: Option<f64>,
    #[serde(default)]
    pub text: Option<String>,
    #[serde(default)]
    pub delta: Option<i32>,
    #[serde(default)]
    pub keys: Option<Vec<String>>,
    #[serde(default)]
    pub label: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Rect {
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

#[derive(Debug, Clone, Serialize)]
pub struct ScreenPoint {
    pub x: i32,
    pub y: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PolicyVerdict {
    pub allowed: bool,
    pub reason: String,
    pub blocked_rule: Option<String>,
    pub payload_sha256: String,
}

/// `requires`: action string must be in the single-step allowlist.
/// `ensures`: all parameters match strict bounds and no blocked keywords appear.
pub fn verify_action(action: &DesktopAction, target_is_elevated: bool, window_focused: bool) -> PolicyVerdict {
    let canonical = serde_json::to_string(action).unwrap_or_default();
    let digest = hex::encode(Sha256::digest(canonical.as_bytes()));

    if target_is_elevated {
        return PolicyVerdict {
            allowed: false,
            reason: "Refusing to control an elevated/UAC window.".into(),
            blocked_rule: Some("elevated_window".into()),
            payload_sha256: digest,
        };
    }

    if !matches!(
        action.action.as_str(),
        "click" | "double_click" | "right_click" | "drag" | "type_text" | "scroll" | "hotkey" | "annotate" | "wait" | "done" | "ask_user"
    ) {
        return PolicyVerdict {
            allowed: false,
            reason: format!("Disallowed action '{}'.", action.action),
            blocked_rule: Some("action_allowlist".into()),
            payload_sha256: digest,
        };
    }

    if action.target.trim().is_empty() || action.expected_change.trim().is_empty() {
        return PolicyVerdict {
            allowed: false,
            reason: "target and expected_change must be non-empty.".into(),
            blocked_rule: Some("contract_non_empty".into()),
            payload_sha256: digest,
        };
    }

    // Check blocked keywords across target, text, reason, and expected_change
    let combined = format!(
        "{} {} {} {}",
        action.target,
        action.text.as_deref().unwrap_or(""),
        action.reason,
        action.expected_change
    )
    .to_lowercase();

    for kw in BLOCKED_KEYWORDS {
        if combined.contains(kw) {
            return PolicyVerdict {
                allowed: false,
                reason: format!("Blocked sensitive/destructive keyword: '{}'.", kw),
                blocked_rule: Some("sensitive_keyword".into()),
                payload_sha256: digest,
            };
        }
    }

    if matches!(
        action.action.as_str(),
        "click" | "double_click" | "right_click" | "drag" | "type_text" | "scroll" | "hotkey"
    ) && !window_focused
    {
        return PolicyVerdict {
            allowed: false,
            reason: "Target window is not in foreground; re-check focus before acting.".into(),
            blocked_rule: Some("focus_required".into()),
            payload_sha256: digest,
        };
    }

    let valid_norm = |v: Option<f64>| matches!(v, Some(n) if n.is_finite() && (0.0..=1.0).contains(&n));

    match action.action.as_str() {
        "click" | "double_click" | "right_click" | "annotate" => {
            if !(valid_norm(action.x) && valid_norm(action.y)) {
                return PolicyVerdict {
                    allowed: false,
                    reason: format!("{} requires finite normalized coordinates x,y in [0, 1].", action.action),
                    blocked_rule: Some("coord_bounds".into()),
                    payload_sha256: digest,
                };
            }
        }
        "drag" => {
            if !(valid_norm(action.x) && valid_norm(action.y) && valid_norm(action.to_x) && valid_norm(action.to_y)) {
                return PolicyVerdict {
                    allowed: false,
                    reason: "drag requires x, y, to_x, to_y all in [0, 1].".into(),
                    blocked_rule: Some("drag_bounds".into()),
                    payload_sha256: digest,
                };
            }
        }
        "hotkey" => {
            let combo = action
                .keys
                .as_ref()
                .map(|ks| {
                    ks.iter()
                        .map(|k| k.trim().to_lowercase())
                        .filter(|k| !k.is_empty())
                        .collect::<Vec<_>>()
                        .join("+")
                })
                .unwrap_or_default();
            if !SAFE_HOTKEYS.contains(&combo.as_str()) {
                return PolicyVerdict {
                    allowed: false,
                    reason: format!("Hotkey '{}' is not in the safe allowlist.", combo),
                    blocked_rule: Some("hotkey_allowlist".into()),
                    payload_sha256: digest,
                };
            }
        }
        "type_text" => match &action.text {
            Some(t) if !t.is_empty() && t.len() <= MAX_TEXT_LEN => {}
            _ => {
                return PolicyVerdict {
                    allowed: false,
                    reason: format!("type_text requires 1..={} characters.", MAX_TEXT_LEN),
                    blocked_rule: Some("text_bounds".into()),
                    payload_sha256: digest,
                };
            }
        },
        "scroll" => match action.delta {
            Some(d) if d != 0 && d.abs() <= MAX_SCROLL_DELTA => {}
            _ => {
                return PolicyVerdict {
                    allowed: false,
                    reason: format!("scroll requires non-zero delta in [-{0}, {0}].", MAX_SCROLL_DELTA),
                    blocked_rule: Some("scroll_bounds".into()),
                    payload_sha256: digest,
                };
            }
        },
        _ => {}
    }

    PolicyVerdict {
        allowed: true,
        reason: "Contract verified.".into(),
        blocked_rule: None,
        payload_sha256: digest,
    }
}

/// Convert crop-relative normalized coordinates `[0,1]` into DPI-aware absolute screen pixels.
pub fn transform_crop_to_screen(norm_x: f64, norm_y: f64, crop_rect: &Rect, monitor_origin_x: i32, monitor_origin_y: i32, dpi_scale: f64) -> Option<ScreenPoint> {
    if !norm_x.is_finite() || !norm_y.is_finite() || !dpi_scale.is_finite() || dpi_scale <= 0.0 {
        return None;
    }
    if !(0.0..=1.0).contains(&norm_x) || !(0.0..=1.0).contains(&norm_y) {
        return None;
    }
    if crop_rect.width <= 0 || crop_rect.height <= 0 {
        return None;
    }
    let rel_x = crop_rect.left as f64 + norm_x * (crop_rect.width as f64);
    let rel_y = crop_rect.top as f64 + norm_y * (crop_rect.height as f64);
    Some(ScreenPoint {
        x: monitor_origin_x + (rel_x * dpi_scale).round() as i32,
        y: monitor_origin_y + (rel_y * dpi_scale).round() as i32,
    })
}

/// Verify approval binding matches current window handle, frame SHA-256, and expiry timestamp.
pub fn verify_approval_binding(
    approved_hwnd: &str,
    current_hwnd: &str,
    approved_frame_sha256: &str,
    current_frame_sha256: &str,
    now_epoch_sec: i64,
    expires_epoch_sec: i64,
) -> Result<(), String> {
    if now_epoch_sec > expires_epoch_sec {
        return Err("Approval has expired.".into());
    }
    if approved_hwnd != current_hwnd {
        return Err("Window handle changed after approval.".into());
    }
    if approved_frame_sha256 != current_frame_sha256 {
        return Err("Frame pixels changed after approval.".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn base_action(action: &str, target: &str) -> DesktopAction {
        DesktopAction {
            action: action.into(),
            target: target.into(),
            expected_change: "Updated".into(),
            reason: "Test".into(),
            x: None,
            y: None,
            to_x: None,
            to_y: None,
            width: None,
            height: None,
            text: None,
            delta: None,
            keys: None,
            label: None,
        }
    }

    #[test]
    fn allows_valid_practice_typing() {
        let mut act = base_action("type_text", "Practice field");
        act.text = Some("Hello, Founder Labs".into());
        assert!(verify_action(&act, false, true).allowed);
    }

    #[test]
    fn rejects_password_field_and_elevated_window() {
        let mut act = base_action("type_text", "Password input");
        act.text = Some("abc".into());
        assert!(!verify_action(&act, false, true).allowed);
        assert!(!verify_action(&act, true, true).allowed);
    }

    #[test]
    fn rejects_out_of_bounds_click_and_unsafe_hotkey() {
        let mut clk = base_action("click", "Button");
        clk.x = Some(1.2);
        clk.y = Some(0.5);
        assert!(!verify_action(&clk, false, true).allowed);

        let mut ok_hk = base_action("hotkey", "Copy");
        ok_hk.keys = Some(vec!["ctrl".into(), "c".into()]);
        assert!(verify_action(&ok_hk, false, true).allowed);

        let mut bad_hk = base_action("hotkey", "Run");
        bad_hk.keys = Some(vec!["win".into(), "r".into()]);
        assert!(!verify_action(&bad_hk, false, true).allowed);
    }

    #[test]
    fn transforms_coordinates_with_dpi_and_negative_origin() {
        let rect = Rect { left: 100, top: 50, width: 400, height: 200 };
        let pt = transform_crop_to_screen(0.5, 0.5, &rect, -1920, 0, 1.5).unwrap();
        assert_eq!(pt.x, -1920 + ((100.0 + 200.0) * 1.5_f64).round() as i32);
        assert_eq!(pt.y, ((50.0 + 100.0) * 1.5_f64).round() as i32);
    }
}
