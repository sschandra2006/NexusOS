#![forbid(unsafe_code)]

use std::io::{self, Read};
use nexus_policy::{transform_crop_to_screen, verify_action, verify_approval_binding, DesktopAction, Rect};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(tag = "cmd")]
enum Request {
    #[serde(rename = "verify_action")]
    VerifyAction {
        action: DesktopAction,
        #[serde(default)]
        target_is_elevated: bool,
        #[serde(default = "default_true")]
        window_focused: bool,
    },
    #[serde(rename = "transform_point")]
    TransformPoint {
        norm_x: f64,
        norm_y: f64,
        crop_rect: Rect,
        #[serde(default)]
        monitor_origin_x: i32,
        #[serde(default)]
        monitor_origin_y: i32,
        #[serde(default = "default_scale")]
        dpi_scale: f64,
    },
    #[serde(rename = "verify_approval_binding")]
    VerifyApprovalBinding {
        approved_hwnd: String,
        current_hwnd: String,
        approved_frame_sha256: String,
        current_frame_sha256: String,
        now_epoch_sec: i64,
        expires_epoch_sec: i64,
    },
}

fn default_true() -> bool {
    true
}

fn default_scale() -> f64 {
    1.0
}

fn main() {
    let mut input = String::new();
    if io::stdin().read_to_string(&mut input).is_err() {
        eprintln!("{{\"error\":\"failed_to_read_stdin\"}}");
        std::process::exit(1);
    }

    match serde_json::from_str::<Request>(&input) {
        Ok(Request::VerifyAction {
            action,
            target_is_elevated,
            window_focused,
        }) => {
            let verdict = verify_action(&action, target_is_elevated, window_focused);
            println!("{}", serde_json::to_string(&verdict).unwrap());
        }
        Ok(Request::TransformPoint {
            norm_x,
            norm_y,
            crop_rect,
            monitor_origin_x,
            monitor_origin_y,
            dpi_scale,
        }) => match transform_crop_to_screen(norm_x, norm_y, &crop_rect, monitor_origin_x, monitor_origin_y, dpi_scale) {
            Some(pt) => println!("{}", serde_json::to_string(&pt).unwrap()),
            None => {
                eprintln!("{{\"error\":\"invalid_coordinates\"}}");
                std::process::exit(2);
            }
        },
        Ok(Request::VerifyApprovalBinding {
            approved_hwnd,
            current_hwnd,
            approved_frame_sha256,
            current_frame_sha256,
            now_epoch_sec,
            expires_epoch_sec,
        }) => match verify_approval_binding(
            &approved_hwnd,
            &current_hwnd,
            &approved_frame_sha256,
            &current_frame_sha256,
            now_epoch_sec,
            expires_epoch_sec,
        ) {
            Ok(()) => println!("{}", serde_json::json!({ "ok": true, "reason": "Approval binding verified." })),
            Err(reason) => println!("{}", serde_json::json!({ "ok": false, "reason": reason })),
        },
        Err(err) => {
            let msg = serde_json::json!({ "allowed": false, "reason": format!("Schema rejected: {err}"), "blocked_rule": "schema_parse" });
            println!("{msg}");
            std::process::exit(3);
        }
    }
}
