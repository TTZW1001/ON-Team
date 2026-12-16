#![windows_subsystem = "windows"]

use std::{io::{BufRead, BufReader, Write}, path::PathBuf, process::{Child, Command, Stdio}, sync::{Mutex, atomic::{AtomicBool, Ordering}}, time::Duration};
use tauri::{Manager, WebviewUrl, WebviewWindowBuilder};
use windows::Win32::{Foundation::{CloseHandle, HANDLE}, System::{JobObjects::*, Threading::{OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE}}, UI::WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, MB_OK}};
mod account_sync;
mod result_badge;

struct Backend { child: Mutex<Child>, job: HANDLE, stopped: AtomicBool, log: PathBuf, control_url:Mutex<String>,data_dir:PathBuf }
// HANDLE is owned until Drop; access to the child is serialized.
unsafe impl Send for Backend {}
unsafe impl Sync for Backend {}
impl Backend {
    fn stop(&self) {
        if self.stopped.swap(true, Ordering::SeqCst) { return; }
        self.log("backend stopping");
        if let Ok(mut child) = self.child.lock() {
            if let Some(mut input) = child.stdin.take() { let _ = input.write_all(b"stop\n"); }
            for _ in 0..20 {
                if child.try_wait().ok().flatten().is_some() { self.log("backend exited"); return; }
                std::thread::sleep(Duration::from_millis(50));
            }
            let _ = child.kill(); let _ = child.wait();
            self.log("backend terminated after grace period");
        }
    }
    fn log(&self, message: &str) {
        if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(&self.log) { let _ = writeln!(file, "{message}"); }
    }
}
impl Drop for Backend {
    fn drop(&mut self) { self.stop(); unsafe { let _ = CloseHandle(self.job); } }
}

fn backend(app: &tauri::App) -> Result<(Backend, String), Box<dyn std::error::Error>> {
    let data_home = app.path().app_local_data_dir()?;
    let executable = std::env::current_exe()?;
    let root = executable.parent().ok_or("missing root")?;
    let directory = if root.join("portable.flag").is_file() {
        root.join("data")
    } else {
        data_home
    };
    std::fs::create_dir_all(&directory)?;
    let resources = app.path().resource_dir()?.join("resources");
    let mut command = Command::new(resources.join("backend/ournotes-data.exe"));
    command.args(["--home"]).arg(&directory).arg("--worker").arg(executable)
        .env("OURNOTES_BASELINE", directory.join("baseline"))
        .env("OURNOTES_WEB", resources.join("web"))
        .env("OURNOTES_COMPUTE_LOCK", directory.join("compute.lock"))
        .current_dir(&directory).stdin(Stdio::piped()).stdout(Stdio::piped())
        .stderr(Stdio::from(std::fs::File::create(directory.join("desktop-startup.log"))?));
    command.env("OURNOTES_EXPERIMENTAL","1");
    use std::os::windows::process::CommandExt;
    command.creation_flags(0x08000000 | 0x00004000); // hidden, below normal
    let mut child = command.spawn()?;
    let job = unsafe {
        let job = CreateJobObjectW(None, None)?;
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let assigned = (|| -> windows::core::Result<()> {
            SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits as *const _ as _, std::mem::size_of_val(&limits) as u32)?;
            let process = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, false, child.id())?;
            let result = AssignProcessToJobObject(job, process);
            let _ = CloseHandle(process); result
        })();
        if let Err(error) = assigned { let _ = child.kill(); let _ = CloseHandle(job); return Err(error.into()); }
        job
    };
    let owned = Backend { child: Mutex::new(child), job, stopped: AtomicBool::new(false), log: directory.join("desktop-lifecycle.log"),control_url:Mutex::new(String::new()),data_dir:directory.clone() };
    let stdout = owned.child.lock().unwrap().stdout.take().ok_or("无法读取本机服务启动状态")?;
    let (tx, rx) = std::sync::mpsc::channel();
    let handle = app.handle().clone();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Some(url) = line.strip_prefix("OURNOTES_READY:") { let _ = tx.send(url.to_owned()); }
            if line == "OURNOTES_RESULTS_READY" {
                let app = handle.clone();
                let _ = handle.run_on_main_thread(move || {
                    if let Some(window) = app.get_webview_window("main") {
                        result_badge::show(&window);
                    }
                });
            }
        }
    });
    let address = rx.recv_timeout(Duration::from_secs(30)).map_err(|_| "本机服务未能启动，请查看用户数据目录中的 desktop-startup.log")?;
    let url: tauri::Url = address.parse()?;
    if url.scheme() != "http" || url.host_str() != Some("127.0.0.1") || url.port().is_none() { return Err("拒绝无效的本机服务地址".into()); }
    *owned.control_url.lock().unwrap()=url.origin().ascii_serialization();
    // WebView writes cookies/cache under the same Windows user profile, never the installation directory.
    let allowed = url.clone();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
        .title("ON-Team")
        .inner_size(840.0, 600.0).min_inner_size(760.0, 540.0)
        .data_directory(directory.join("webview"))
        .on_navigation(move |to| to.origin() == allowed.origin())
        .build()?;
    Ok((owned, address))
}

fn sync_offline(auth: bool) -> Result<i32,Box<dyn std::error::Error>> {
    use std::io::Read;
    use std::os::windows::process::CommandExt;
    let mut input=Vec::new();std::io::stdin().take(18*1024*1024+1).read_to_end(&mut input)?;
    if input.len()>18*1024*1024 {return Err("offline request too large".into());}
    let exe=std::env::current_exe()?;
    let mut child=Command::new(exe.parent().ok_or("missing root")?.join("resources/backend/ournotes-data.exe"))
        .arg(if auth {"--p5-auth-worker"} else {"--p5-sync-worker"}).env("OURNOTES_EXPERIMENTAL","1").env("PYTHONUTF8","1").env("PYTHONIOENCODING","utf-8").stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null())
        .creation_flags(0x08000000|0x00004000).spawn()?;
    // Native owner bounds lifetime of the actual synchronization component, including cancellation/crash.
    let job=unsafe {CreateJobObjectW(None,None)?};
    let assigned=unsafe {
        let mut limits=JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_PROCESS_MEMORY;
        limits.ProcessMemoryLimit=768*1024*1024;
        let r=SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits as *const _ as _,std::mem::size_of_val(&limits) as u32)
            .and_then(|_|{let p=OpenProcess(PROCESS_SET_QUOTA|PROCESS_TERMINATE,false,child.id())?;let r=AssignProcessToJobObject(job,p);let _=CloseHandle(p);r});r
    };
    if assigned.is_err() {let _=child.kill();let _=child.wait();unsafe{let _=CloseHandle(job);}return Err("sync containment failed".into());}
    let result=(|| -> Result<i32,Box<dyn std::error::Error>> {
        let mut pipe=child.stdin.take().ok_or("missing sync pipe")?;pipe.write_all(&input)?;drop(pipe);input.clear();
        for line in BufReader::new(child.stdout.take().ok_or("missing sync output")?).lines() {
            let line=line?;if line.len()>18*1024*1024 {return Err("sync output too large".into());}
            println!("{line}");let _=std::io::stdout().flush();
        }
        Ok(child.wait()?.code().unwrap_or(2))
    })();
    if child.try_wait()?.is_none(){let _=child.kill();let _=child.wait();}
    unsafe{let _=CloseHandle(job);}result
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if matches!(args.first().map(String::as_str),Some("--sync-offline"|"--auth-once")) {
        let code=match sync_offline(args[0]=="--auth-once"){Ok(code)=>code,Err(e)=>{
            println!("{}",serde_json::json!({"type":"error","message":"本地同步组件未能启动或通信中断，卡库未改变","diagnostic":e.to_string()}));2
        }};
        std::process::exit(code);
    }
    if args.first().map(String::as_str) == Some("--compute") {
        std::process::exit(ournotes_p0_probe::worker::run(args.into_iter().skip(1).collect()));
    }
    let builder = tauri::Builder::default();
    let builder=builder.manage(account_sync::NativeSync::default()).invoke_handler(tauri::generate_handler![account_sync::account_status,account_sync::account_read,account_sync::account_cancel,account_sync::account_forget]);
    // QA profiles must never focus or send startup arguments to a user's open window.
    let builder=if cfg!(debug_assertions) && std::env::var_os("OURNOTES_DESKTOP_TEST_HOME").is_some() {builder} else {
        builder.plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") { let _ = window.unminimize(); let _ = window.set_focus(); }
        }))
    };
    let result = builder
        .setup(|app| { let (helper, _) = backend(app)?; app.manage(helper); Ok(()) })
        .build(tauri::generate_context!());
    match result {
        Ok(app) => app.run(|handle, event| {
            if matches!(event, tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit) {
                if let Some(helper) = handle.try_state::<Backend>() {
                    helper.log(if matches!(event, tauri::RunEvent::Exit) {"exit"} else {"exit requested"});
                    helper.stop();
                }
                if let tauri::RunEvent::ExitRequested { code, .. } = event {
                    // The Python adapter has acknowledged shutdown (or was reaped).
                    // End the native process here: after Destroyed, the Windows
                    // event pump need not run another turn to release our jobs.
                    // OS handle closure also enforces KILL_ON_JOB_CLOSE on crashes.
                    std::process::exit(code.unwrap_or(0));
                }
            }
        }),
        Err(error) => {
            let message: Vec<u16> = format!("启动未完成：{error}\n\nWindows 11 需要 Microsoft Edge WebView2 Runtime。请查看随附的使用说明。\0").encode_utf16().collect();
            unsafe { MessageBoxW(None, windows::core::PCWSTR(message.as_ptr()), windows::core::w!("ON-Team"), MB_OK | MB_ICONERROR); }
            std::process::exit(1);
        }
    }
}
