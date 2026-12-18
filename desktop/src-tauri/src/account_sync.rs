//! User-triggered, profile-scoped account reads. Credentials never use local HTTP.
use std::{io::{BufRead,BufReader,Read,Write},net::{TcpStream,SocketAddr},path::PathBuf,process::{Command,Stdio},sync::{Arc,atomic::{AtomicBool,Ordering},mpsc},time::{Duration,Instant}};
use serde_json::{Value,json};
use tauri::{Manager,WebviewWindow,AppHandle,State};
use windows::{core::{PCWSTR,PWSTR},Win32::{Foundation::{CloseHandle,ERROR_NOT_FOUND,HANDLE},Security::Credentials::*,System::{JobObjects::*,Threading::{OpenProcess,PROCESS_SET_QUOTA,PROCESS_TERMINATE,GetCurrentProcess,GetProcessAffinityMask,BELOW_NORMAL_PRIORITY_CLASS}}}};

#[derive(Default)]
pub struct NativeSync { pub running:Arc<AtomicBool>,pub cancel:Arc<AtomicBool> }
struct Busy(Arc<AtomicBool>);
impl Drop for Busy {fn drop(&mut self){self.0.store(false,Ordering::SeqCst);}}
fn wipe(bytes:&mut [u8]) {for byte in bytes {unsafe{std::ptr::write_volatile(byte,0)}} std::sync::atomic::compiler_fence(Ordering::SeqCst);}
struct Secret(Vec<u8>);
impl Drop for Secret {fn drop(&mut self){wipe(&mut self.0);}}
struct Saved {account:String,password:Secret}
struct Control {origin:String,token:String,home:PathBuf}
impl Control {
    fn request(&self,path:&str,value:Option<&Value>)->Result<Value,String>{
        let authority=self.origin.strip_prefix("http://").ok_or("本机服务地址无效")?;
        let address:SocketAddr=authority.parse().map_err(|_|"本机服务地址无效")?;
        if !address.ip().is_loopback(){return Err("拒绝非本机请求".into());}
        let mut stream=TcpStream::connect_timeout(&address,Duration::from_secs(3)).map_err(|_|"连接本机服务失败")?;
        stream.set_read_timeout(Some(Duration::from_secs(if path=="/api/account-sync/apply" {90}else{25}))).map_err(|_|"设置读取期限失败")?;
        stream.set_write_timeout(Some(Duration::from_secs(3))).map_err(|_|"设置写入期限失败")?;
        let body=value.map(|v|serde_json::to_vec(v).unwrap_or_default()).unwrap_or_default();
        let header=format!("{} {} HTTP/1.0\r\nHost: {}\r\nOrigin: {}\r\nX-Local-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",if value.is_some(){"POST"}else{"GET"},path,authority,self.origin,self.token,body.len());
        stream.write_all(header.as_bytes()).and_then(|_|stream.write_all(&body)).map_err(|_|"本机请求未完成")?;
        let mut bytes=Vec::new();stream.take(5*1024*1024).read_to_end(&mut bytes).map_err(|_|"本机响应未完成")?;
        let split=bytes.windows(4).position(|w|w==b"\r\n\r\n").ok_or("本机响应无效")?;
        let response:Value=serde_json::from_slice(&bytes[split+4..]).map_err(|_|"本机响应无效")?;
        if !bytes.starts_with(b"HTTP/1.0 200") && !bytes.starts_with(b"HTTP/1.1 200") {
            return Err(response.get("error").and_then(Value::as_str).unwrap_or("本机操作未完成").to_owned());
        }
        Ok(response)
    }
    fn target(&self)->Vec<u16>{format!("OurNotes:global-hmt:{}",self.home.to_string_lossy()).encode_utf16().chain(Some(0)).collect()}
}
fn trusted_window(window:&WebviewWindow,app:&AppHandle)->Result<Control,String>{
    let backend=app.state::<crate::Backend>();
    let origin=backend.control_url.lock().map_err(|_|"本机服务尚未就绪")?.clone();
    if window.label()!="main" || window.url().map_err(|_|"页面地址无效")?.origin().ascii_serialization()!=origin {return Err("拒绝其他页面调用登录功能".into());}
    Ok(Control{origin,token:String::new(),home:backend.data_dir.clone()})
}
fn control(window:&WebviewWindow,app:&AppHandle)->Result<Control,String>{
    let mut c=trusted_window(window,app)?;
    c.token=c.request("/api/desktop",None)?.get("token").and_then(Value::as_str).ok_or("本机服务尚未就绪")?.to_owned();Ok(c)
}
fn component(app:&AppHandle, home:&std::path::Path)->Result<Option<PathBuf>,String>{
    let resources=plain_path(app.path().resource_dir().map_err(|_|"无法定位登录组件")?).join("resources");
    for file in ["auth-runtime/runtime/python.exe","auth/bridge.py","backend/ournotes-data.exe"] {
        if !resources.join(file).is_file(){return Err("登录组件文件不完整，请重新安装或完整解压程序。".into())}
    }
    let shared=std::env::var_os("LOCALAPPDATA").map(PathBuf::from).or_else(||app.path().local_data_dir().ok()).map(|dir|plain_path(dir).join("ON-Team-Components"));
    Ok(shared.into_iter().chain([plain_path(home.to_path_buf()).join("account-component")])
        .find(|path|path.join("sdk.xml").is_file()||path.join("sdk.bhk.xml").is_file()))
}
fn plain_path(path:PathBuf)->PathBuf{
    let text=path.to_string_lossy();
    if let Some(rest)=text.strip_prefix("\\\\?\\") {if rest.as_bytes().get(1)==Some(&b':'){return PathBuf::from(rest)}}
    path
}
fn test_mode(c:&Control,root:&std::path::Path)->Result<bool,String>{
    let test=cfg!(debug_assertions)&&std::env::var("OURNOTES_SYNC_TEST").as_deref()==Ok("1");
    if !test {return Ok(false)}
    let scope=root.parent().and_then(|p|p.parent()).ok_or("测试路径无效")?.join("artifacts");
    if std::env::var_os("OURNOTES_DESKTOP_TEST_HOME").is_none()||!plain_path(c.home.clone()).starts_with(scope){return Err("拒绝在非测试目录运行离线检查".into())}
    Ok(test)
}
fn saved(c:&Control)->Result<Option<Saved>,String>{
    let target=c.target();let mut pointer=std::ptr::null_mut();
    unsafe {
        if let Err(e)=CredReadW(PCWSTR(target.as_ptr()),CRED_TYPE_GENERIC,None,&mut pointer) {
            if e.code()==windows::core::HRESULT::from_win32(ERROR_NOT_FOUND.0){return Ok(None)}
            return Err("Windows 登录信息暂时不可用".into());
        }
        let item=&mut *pointer;
        let account=item.UserName.to_string().unwrap_or_default();
        let password=if item.CredentialBlobSize<=4096 && item.CredentialBlobSize>0 {
            let blob=std::slice::from_raw_parts_mut(item.CredentialBlob,item.CredentialBlobSize as usize);
            let copy=blob.to_vec();wipe(blob);Secret(copy)
        }else{Secret(Vec::new())};
        CredFree(pointer.cast());Ok(Some(Saved{account,password}))
    }
}
fn forget(c:&Control)->Result<(),String>{
    let target=c.target();
    unsafe {match CredDeleteW(PCWSTR(target.as_ptr()),CRED_TYPE_GENERIC,None){
        Ok(())=>Ok(()),Err(e) if e.code()==windows::core::HRESULT::from_win32(ERROR_NOT_FOUND.0)=>Ok(()),_=>Err("未能清除 Windows 登录信息，请稍后重试".into())}}
}
fn remember(c:&Control,account:&str,password:&mut [u8],keep_account:bool,keep_password:bool)->Result<(),String>{
    if !keep_account && !keep_password{return forget(c)}
    if keep_password && password.len()>2560{return Err("读取成功，但密码超过 Windows 保存长度，本次没有保存密码".into())}
    let mut target=c.target();let mut username:Vec<u16>=account.encode_utf16().chain(Some(0)).collect();
    let mut item=CREDENTIALW::default();item.Type=CRED_TYPE_GENERIC;item.Persist=CRED_PERSIST_LOCAL_MACHINE;
    item.TargetName=PWSTR(target.as_mut_ptr());item.UserName=PWSTR(username.as_mut_ptr());
    if keep_password{item.CredentialBlob=password.as_mut_ptr();item.CredentialBlobSize=password.len() as u32;}
    unsafe{CredWriteW(&item,0).map_err(|_|"读取成功，但登录信息未能保存到 Windows".into())}
}

#[tauri::command]
pub fn account_status(window:WebviewWindow,app:AppHandle)->Result<Value,String>{
    let c=trusted_window(&window,&app)?;let value=saved(&c);let vault_ok=value.is_ok();let value=value.ok().flatten();
    let root=component(&app,&c.home)?;let test=if let Some(root)=&root{test_mode(&c,root)?}else{false};
    Ok(json!({"available":root.is_some(),"account":value.as_ref().map(|v|&v.account),"hasSavedPassword":value.as_ref().map(|v|!v.password.0.is_empty()).unwrap_or(false),"vaultAvailable":vault_ok,"offlineTest":test}))
}
#[tauri::command]
pub fn account_forget(window:WebviewWindow,app:AppHandle,state:State<'_,NativeSync>)->Result<(),String>{
    if state.running.load(Ordering::SeqCst){return Err("请先取消正在进行的读取".into())}forget(&control(&window,&app)?)
}
#[tauri::command]
pub fn account_cancel(window:WebviewWindow,app:AppHandle,state:State<'_,NativeSync>)->Result<(),String>{
    control(&window,&app)?;state.cancel.store(true,Ordering::SeqCst);Ok(())
}
struct Job(HANDLE);
impl Drop for Job{fn drop(&mut self){unsafe{let _=CloseHandle(self.0);}}}
fn contained(pid:u32)->Result<Job,String>{
    unsafe {
        let job=Job(CreateJobObjectW(None,None).map_err(|_|"无法保护读取进程")?);
        let mut limits=JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();let(mut mask,mut system)=(0usize,0usize);
        GetProcessAffinityMask(GetCurrentProcess(),&mut mask,&mut system).map_err(|_|"无法设置读取资源限制")?;
        limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_PROCESS_MEMORY|JOB_OBJECT_LIMIT_AFFINITY|JOB_OBJECT_LIMIT_PRIORITY_CLASS;
        limits.BasicLimitInformation.Affinity=mask&mask.wrapping_neg();limits.BasicLimitInformation.PriorityClass=BELOW_NORMAL_PRIORITY_CLASS.0;
        limits.ProcessMemoryLimit=768*1024*1024;
        SetInformationJobObject(job.0,JobObjectExtendedLimitInformation,&limits as *const _ as _,std::mem::size_of_val(&limits) as u32).map_err(|_|"无法设置读取资源限制")?;
        let process=OpenProcess(PROCESS_SET_QUOTA|PROCESS_TERMINATE,false,pid).map_err(|_|"无法保护读取进程")?;
        let result=AssignProcessToJobObject(job.0,process);let _=CloseHandle(process);result.map_err(|_|"无法保护读取进程")?;Ok(job)
    }
}
fn message(code:&str)->String {match code{
    "credentials_rejected"|"account_not_found"=>"账号或密码未通过验证，请核对后再试。",
    "verification_required"=>"游戏要求额外验证，请在官方游戏中处理后再试。",
    "rate_limited"=>"请求过于频繁，请停止并稍后再试。",
    "game_maintenance"=>"游戏正在维护，请稍后再试。",
    "game_client_update_required"|"unsupported_master_version_response"=>"游戏版本已变化，当前读取组件暂不支持。卡库没有改变。",
    "missing_current_growth"=>"游戏返回的卡库里没有可读取的成员卡，已停止，卡库没有改变。",
    "game_rpc_unavailable"|"game_rpc_deadline_exceeded"=>"暂时连接不到游戏服务器，请检查网络后再试。",
    _=>"账号读取未完成，卡库没有改变。请稍后再试或使用文件导入。"}.into()}

fn run(c:Control,app:AppHandle,mut input:Value,cancel:Arc<AtomicBool>)->Result<Value,String>{
    let keys=["account","password","useSaved","rememberAccount","rememberPassword","consent"];
    if !input.is_object()||input.as_object().unwrap().keys().any(|k|!keys.contains(&k.as_str()))||input["consent"]!=true{return Err("请主动确认本次账号读取".into())}
    let account=input["account"].as_str().unwrap_or("").trim().to_owned();
    let mut password=Secret(match input.get_mut("password").map(Value::take){Some(Value::String(s))=>s.into_bytes(),_=>Vec::new()});
    if input["useSaved"]==true {
        let mut value=saved(&c)?.ok_or("请重新输入密码")?;
        if !value.account.eq_ignore_ascii_case(&account){return Err("账号已改变，请重新输入密码".into())}
        password=Secret(std::mem::take(&mut value.password.0));
    }
    if account.is_empty()||account.len()>320||account.chars().any(char::is_control)||password.0.is_empty()||password.0.len()>4096{return Err("请填写有效账号和密码".into())}
    if input["rememberPassword"]==true && input["rememberAccount"]!=true{return Err("保存密码时需要同时记住账号".into())}
    let root=component(&app,&c.home)?.ok_or("本机缺少读取组件，请先使用文件导入")?;
    let resources=app.path().resource_dir().map_err(|_|"读取组件位置无效")?.join("resources");
    if cancel.load(Ordering::SeqCst){return Err("已取消读取，尚未登录游戏。".into());}
    let ticket=c.request("/api/account-sync/begin",Some(&json!({})))?;
    let result=(||{
        let catalog=c.request("/api/catalog",None)?;
        let hint=catalog["sources"]["clientVersion"].as_str();
        use std::os::windows::process::CommandExt;
        let test=test_mode(&c,&root)?;
        let mut request=json!({"action":if test{"offline-test"}else{"login-once"},"component":root,"account":account,"password":std::str::from_utf8(&password.0).map_err(|_|"密码格式无效")?,"consent":true,"clientVersionHint":hint});
        let mut payload=Secret(serde_json::to_vec(&request).map_err(|_|"读取请求无效")?);
        if let Some(Value::String(s))=request.get_mut("password").map(Value::take){let mut bytes=s.into_bytes();wipe(&mut bytes)};drop(request);
        let mut command=Command::new(resources.join("backend/ournotes-data.exe"));
        command.arg("--p5-auth-worker").env("OURNOTES_EXPERIMENTAL","1").env("OURNOTES_LOCAL_ACCOUNT_SYNC","1")
            .env_remove("GRPC_TRACE").env_remove("GRPC_VERBOSITY").env_remove("SSLKEYLOGFILE")
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).creation_flags(0x08000000|0x00004000);
        if !test{for key in ["OURNOTES_SYNC_TEST","OURNOTES_SYNC_FIXTURE","OURNOTES_SYNC_TEST_DELAY_MS"]{command.env_remove(key);}}
        let mut child=command.spawn().map_err(|_|"读取组件启动失败")?;
        let job=match contained(child.id()){Ok(v)=>v,Err(e)=>{let _=child.kill();let _=child.wait();return Err(e)}};
        let outcome=(||{
            child.stdin.take().ok_or("读取管道未就绪")?.write_all(&payload.0).map_err(|_|"读取管道中断")?;wipe(&mut payload.0);
            let output=child.stdout.take().ok_or("读取管道未就绪")?;let(tx,rx)=mpsc::sync_channel(8);
            std::thread::spawn(move||{let mut reader=BufReader::new(output);loop{let mut bytes=Vec::new();let read=std::io::Read::take(&mut reader,4*1024*1024+1).read_until(b'\n',&mut bytes);match read{Ok(0)|Err(_)=>break,_=>{if tx.send(bytes).is_err(){return}}}}});
            let start=Instant::now();let mut total=0;let mut snapshot=None;
            let timeout=if test{std::env::var("OURNOTES_SYNC_TEST_TIMEOUT_MS").ok().and_then(|v|v.parse::<u64>().ok()).unwrap_or(120000).clamp(500,120000)}else{120000};
            loop {
                if cancel.load(Ordering::SeqCst){return Err("已取消读取，卡库没有改变。".into())}
                if start.elapsed()>Duration::from_millis(timeout){return Err("读取超时，已停止；卡库没有改变。".into())}
                match rx.recv_timeout(Duration::from_millis(100)){
                    Ok(bytes)=>{total+=bytes.len();if total>4*1024*1024{return Err("读取结果超过安全限制".into())}
                        let value:Value=serde_json::from_slice(&bytes).map_err(|_|"读取组件响应无效")?;
                        match value["type"].as_str(){
                            Some("authProgress")=>{let mut v=ticket.clone();v["phase"]=value["phase"].clone();c.request("/api/account-sync/progress",Some(&v))?;},
                            Some("error")=>return Err(message(value["code"].as_str().unwrap_or("unknown"))),
                            Some("rawObservation")=>snapshot=Some(value["value"]["snapshot"].clone()),_=>return Err("读取组件响应无效".into())}
                    },Err(mpsc::RecvTimeoutError::Timeout)=>continue,Err(_)=>break
                }
            }
            if cancel.load(Ordering::SeqCst){return Err("已取消读取，卡库没有改变。".into())}
            let mut value=ticket.clone();value["snapshot"]=snapshot.ok_or("读取未完成，卡库没有改变。")?;
            let preview=c.request("/api/account-sync/apply",Some(&value))?;
            // The atomic save may already have completed while cancellation
            // arrived. Never falsely report an applied update as unchanged.
            if cancel.load(Ordering::SeqCst) && preview["updated"]!=true{return Err("已取消读取，卡库没有改变。".into())}
            let warning=remember(&c,&account,&mut password.0,input["rememberAccount"]==true,input["rememberPassword"]==true).err();
            Ok(json!({"preview":preview,"notice":warning}))
        })();
        drop(job);if child.try_wait().ok().flatten().is_none(){let _=child.kill();}let _=child.wait();outcome
    })();
    if result.is_err(){let mut stop=ticket;stop["cancelled"]=Value::Bool(cancel.load(Ordering::SeqCst));let _=c.request("/api/account-sync/stop",Some(&stop));}
    result
}
#[tauri::command]
pub async fn account_read(window:WebviewWindow,app:AppHandle,state:State<'_,NativeSync>,input:Value)->Result<Value,String>{
    let c=control(&window,&app)?;
    if state.running.compare_exchange(false,true,Ordering::SeqCst,Ordering::SeqCst).is_err(){return Err("正在读取账号，请稍候".into())}
    state.cancel.store(false,Ordering::SeqCst);let cancel=state.cancel.clone();let busy=Busy(state.running.clone());
    tauri::async_runtime::spawn_blocking(move||{let _busy=busy;run(c,app,input,cancel)}).await.map_err(|_|"读取任务未完成".to_owned())?
}
