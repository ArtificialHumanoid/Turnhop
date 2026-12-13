use codex_install_context::InstallContext;
use std::ffi::OsStr;
use std::sync::OnceLock;

/// The current Codex CLI version as embedded at compile time.
pub const CODEX_CLI_VERSION: &str = env!("CARGO_PKG_VERSION");

/// Threadline shares the client and protocol with Codex. Only the packaged
/// entrypoint selects its presentation, release version and update policy.
pub fn threadline_version() -> Option<&'static str> {
    static VERSION: OnceLock<Option<String>> = OnceLock::new();
    VERSION
        .get_or_init(|| {
            let exe = std::env::current_exe().ok()?;
            let name = if cfg!(windows) {
                "threadline.exe"
            } else {
                "threadline"
            };
            if exe.file_name()? != OsStr::new(name) {
                return None;
            }
            Some(
                InstallContext::current()
                    .package_manifest()
                    .map_or_else(|| CODEX_CLI_VERSION.to_string(), |m| m.version.to_string()),
            )
        })
        .as_deref()
}

pub(crate) fn command_name() -> &'static str {
    if threadline_version().is_some() {
        "threadline"
    } else {
        "codex"
    }
}

pub(crate) fn composer_placeholder() -> &'static str {
    if threadline_version().is_some() {
        "Ask Threadline to do anything"
    } else {
        "Ask Codex to do anything"
    }
}
