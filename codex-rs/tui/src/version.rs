// Modified by the Turnhop project from OpenAI Codex.

/// The current Codex CLI version as embedded at compile time.
pub const CODEX_CLI_VERSION: &str = env!("CARGO_PKG_VERSION");

pub use codex_install_context::turnhop_version;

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
