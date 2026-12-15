// Modified by the Turnhop project from OpenAI Codex 0.177.4.

use codex_install_context::InstallContext;
use std::ffi::OsStr;
use std::sync::OnceLock;

/// The current Codex CLI version as embedded at compile time.
pub const CODEX_CLI_VERSION: &str = env!("CARGO_PKG_VERSION");

/// Turnhop shares the client and protocol with Codex. Only the packaged
/// entrypoint selects its presentation, release version and update policy.
pub fn turnhop_version() -> Option<&'static str> {
    static VERSION: OnceLock<Option<String>> = OnceLock::new();
    VERSION
        .get_or_init(|| {
            let exe = std::env::current_exe().ok()?;
            let name = if cfg!(windows) {
                "turnhop.exe"
            } else {
                "turnhop"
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
    if turnhop_version().is_some() {
        "turnhop"
    } else {
        "codex"
    }
}

pub(crate) fn composer_placeholder() -> &'static str {
    if turnhop_version().is_some() {
        "Ask Turnhop to do anything"
    } else {
        "Ask Codex to do anything"
    }
}
