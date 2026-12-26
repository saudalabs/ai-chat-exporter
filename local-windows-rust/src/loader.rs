//! Windows GNU only. Resolve the two SDK entry points used by wry 0.58
//! after loading our bundled copy by absolute path, never by PATH lookup.
use std::{
    ffi::{c_char, c_void},
    fs::OpenOptions,
    io::{self, Read, Write},
    os::windows::{ffi::OsStrExt, fs::OpenOptionsExt},
    sync::OnceLock,
};

const DLL: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/WebView2Loader.dll"));
type Create = unsafe extern "system" fn(*const u16, *const u16, *mut c_void, *mut c_void) -> i32;
type Version = unsafe extern "system" fn(*const u16, *mut *mut u16) -> i32;
static SDK: OnceLock<(Create, Version)> = OnceLock::new();

#[link(name = "kernel32")]
unsafe extern "system" {
    fn LoadLibraryExW(path: *const u16, file: *mut c_void, flags: u32) -> *mut c_void;
    fn GetProcAddress(module: *mut c_void, name: *const c_char) -> *mut c_void;
}

pub fn init() -> io::Result<()> {
    let path = std::path::absolute(crate::scanner::data_dir().join(env!("LOADER_NAME")))?;
    if !path.is_file() {
        crate::model::atomic_file(&path, |out| out.write_all(DLL))?;
    }
    // Deny writing/deletion between checking the bytes and loading the SDK.
    let mut file = OpenOptions::new().read(true).share_mode(1).open(&path)?;
    let mut data = Vec::new();
    (&mut file).take(DLL.len() as u64 + 1).read_to_end(&mut data)?;
    if data != DLL {
        return Err(io::Error::other("Unexpected WebView2 loader contents"));
    }
    let wide: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    // SAFETY: NUL-terminated absolute path. Dependencies come from System32.
    // The handle remains loaded for the lifetime of the process.
    unsafe {
        let module = LoadLibraryExW(wide.as_ptr(), std::ptr::null_mut(), 0x800);
        if module.is_null() {
            return Err(io::Error::last_os_error());
        }
        let create = GetProcAddress(module, c"CreateCoreWebView2EnvironmentWithOptions".as_ptr());
        let version = GetProcAddress(module, c"GetAvailableCoreWebView2BrowserVersionString".as_ptr());
        if create.is_null() || version.is_null() {
            return Err(io::Error::last_os_error());
        }
        // The signatures match the WebView2 SDK bindings in webview2-com-sys.
        let _ = SDK.set((
            std::mem::transmute::<*mut c_void, Create>(create),
            std::mem::transmute::<*mut c_void, Version>(version),
        ));
    }
    Ok(())
}

// Supply these imports locally so the PE loader has no dependency on a sidecar.
#[unsafe(export_name = "CreateCoreWebView2EnvironmentWithOptions")]
unsafe extern "system" fn create(
    browser: *const u16, data: *const u16, options: *mut c_void, handler: *mut c_void,
) -> i32 {
    unsafe { (SDK.get().unwrap().0)(browser, data, options, handler) }
}

#[unsafe(export_name = "GetAvailableCoreWebView2BrowserVersionString")]
unsafe extern "system" fn version(browser: *const u16, output: *mut *mut u16) -> i32 {
    unsafe { (SDK.get().unwrap().1)(browser, output) }
}
