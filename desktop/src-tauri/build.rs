fn main() {
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&["account_status","account_read","account_cancel","account_forget"])
    )).unwrap();
}
