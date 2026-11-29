fn main() {
    slint_build::compile("ui/main.slint").expect("Slint UI compilation failed");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let mut res = winres::WindowsResource::new();
        res.set_icon("assets/focus.ico");
        res.compile().expect("Windows icon resource failed");
    }
}
