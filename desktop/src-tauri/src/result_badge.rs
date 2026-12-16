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
    let _ = window.set_overlay_icon(Some(dot()));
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

fn dot() -> Image<'static> {
    let mut pixels = Vec::with_capacity(16 * 16 * 4);
    for y in 0_i32..16 {
        for x in 0_i32..16 {
            let distance = (2 * x - 15).pow(2) + (2 * y - 15).pow(2);
            let color = match distance {
                0..=121 => [31, 103, 228, 255],
                122..=196 => [255, 255, 255, 255],
                _ => [0, 0, 0, 0],
            };
            pixels.extend_from_slice(&color);
        }
    }
    Image::new_owned(pixels, 16, 16)
}
