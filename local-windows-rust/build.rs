use std::{env, fs, path::PathBuf, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=Cargo.lock");
    println!("cargo:rerun-if-changed=assets/app.rc");
    println!("cargo:rerun-if-changed=assets/icon.ico");

    let target_os = env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let target_env = env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());

    // Compile and link native Windows executable icon (.ico via windres)
    if target_os == "windows" && target_env == "gnu" {
        let rc = PathBuf::from("assets/app.rc");
        let ico = PathBuf::from("assets/icon.ico");
        if rc.is_file() && ico.is_file() {
            let res_obj = out.join("app_icon.o");
            let status = Command::new("windres")
                .args(["-i", "assets/app.rc", "-o"])
                .arg(&res_obj)
                .args(["-O", "coff", "-I", "assets"])
                .status();
            match status {
                Ok(s) if s.success() => {
                    println!("cargo:rustc-link-arg={}", res_obj.display());
                }
                Ok(s) => println!("cargo:warning=windres exited with {s}; building without exe icon"),
                Err(e) => println!("cargo:warning=windres not available ({e}); building without exe icon"),
            }
        }
    }

    // MSVC links the static SDK. MinGW normally needs WebView2Loader.dll next to
    // the executable. Bundle the same SDK binary as the locked webview2-com-sys.
    if target_os != "windows" || target_env != "gnu" {
        return;
    }
    let arch = match env::var("CARGO_CFG_TARGET_ARCH").unwrap().as_str() {
        "x86_64" => "x64",
        "x86" => "x86",
        "aarch64" => "arm64",
        other => panic!("Unsupported WebView2 architecture {other}"),
    };
    let version = include_str!("Cargo.lock")
        .split_once("name = \"webview2-com-sys\"").unwrap().1
        .split('"').nth(1).unwrap();
    let home = env::var_os("CARGO_HOME").map(PathBuf::from)
        .unwrap_or_else(|| env::home_dir().unwrap().join(".cargo"));
    let loader = fs::read_dir(home.join("registry/src")).unwrap()
        .flatten()
        .filter(|entry| entry.file_name().to_string_lossy().starts_with("index.crates.io-"))
        .map(|entry| entry.path().join(format!("webview2-com-sys-{version}"))
            .join(arch).join("WebView2Loader.dll"))
        .find(|path| path.is_file())
        .expect("WebView2 SDK missing from local crates.io cache");
    println!("cargo:rerun-if-changed={}", loader.display());
    println!("cargo:rustc-env=LOADER_NAME=WebView2Loader-{version}-{arch}.dll");
    fs::copy(&loader, out.join("WebView2Loader.dll"))
        .unwrap_or_else(|e| panic!("Cannot bundle {}: {e}", loader.display()));
}
