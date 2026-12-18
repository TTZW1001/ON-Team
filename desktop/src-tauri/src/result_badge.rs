use tauri::{WebviewWindow, image::Image};
use windows::{
    Win32::{
        Foundation::{HWND, LPARAM, LRESULT, WPARAM},
        System::Com::{CLSCTX_SERVER, CoCreateInstance},
        UI::{
            Shell::{DefSubclassProc, ITaskbarList3, RemoveWindowSubclass, SetWindowSubclass, TaskbarList},
            WindowsAndMessaging::{GetForegroundWindow, HICON, WM_ACTIVATE, WM_NCDESTROY},
        },
    },
    core::PCWSTR,
};

pub fn show(window: &WebviewWindow) {
    let Ok(handle) = window.hwnd() else { return };
    let hwnd = HWND(handle.0);
    // The desktop calls this on the UI thread. On Windows, WebView focus events
    // can miss taskbar activation, so watch the native window until acknowledged.
    unsafe {
        if GetForegroundWindow() == hwnd
            || !SetWindowSubclass(hwnd, Some(on_activation), 1, 0).as_bool()
        {
            return;
        }
    }
    let _ = window.set_overlay_icon(Some(result_count()));
}

unsafe extern "system" fn on_activation(
    hwnd: HWND, message: u32, wparam: WPARAM, lparam: LPARAM, id: usize, _data: usize,
) -> LRESULT {
    unsafe {
        if message == WM_ACTIVATE && wparam.0 & 0xffff != 0 {
            if let Ok(taskbar) = CoCreateInstance::<_, ITaskbarList3>(&TaskbarList, None, CLSCTX_SERVER) {
                if taskbar.HrInit().is_ok()
                    && taskbar.SetOverlayIcon(hwnd, HICON::default(), PCWSTR::null()).is_ok()
                {
                    let _ = RemoveWindowSubclass(hwnd, Some(on_activation), id);
                }
            }
        } else if message == WM_NCDESTROY {
            let _ = RemoveWindowSubclass(hwnd, Some(on_activation), id);
        }
        DefSubclassProc(hwnd, message, wparam, lparam)
    }
}

// One unread result. Supersample the circle and numeral at taskbar size.
fn result_count() -> Image<'static> {
    let mut pixels = Vec::with_capacity(16 * 16 * 4);
    for y in 0..16 {
        for x in 0..16 {
            let (mut covered, mut white) = (0u32, 0u32);
            for sy in 0..4 {
                for sx in 0..4 {
                    let u = x as f32 + (sx as f32 + 0.5) / 4.0;
                    let v = y as f32 + (sy as f32 + 0.5) / 4.0;
                    if (u - 8.0).powi(2) + (v - 8.0).powi(2) > 7.85 * 7.85 { continue; }
                    covered += 1;
                    if (7.8..9.4).contains(&u) && (3.6..12.4).contains(&v)
                        || (5.6..7.8).contains(&u) && (0.0..1.75).contains(&(v - 3.6 - (7.8 - u) * 0.72)) {
                        white += 1;
                    }
                }
            }
            let gray = (32 + 223 * white / covered.max(1)) as u8;
            pixels.extend_from_slice(&[gray, gray, gray, (covered * 255 / 16) as u8]);
        }
    }
    Image::new_owned(pixels, 16, 16)
}
