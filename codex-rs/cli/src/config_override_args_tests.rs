// Modified by the Turnhop project from OpenAI Codex.

//! Regression coverage for overrides split across CLI command boundaries.

use super::command_for_package;
use super::try_parse_from;
use crate::Subcommand;
use crate::mcp_cmd::McpSubcommand;
use pretty_assertions::assert_eq;

#[test]
fn turnhop_identifies_its_own_package_and_update_path() {
    let mut cli = command_for_package(Some("0.177.4-turnhop.0"));
    assert_eq!(cli.get_bin_name(), Some("turnhop"));
    assert_eq!(cli.render_version().trim(), "turnhop 0.177.4-turnhop.0");
    let help = cli.render_long_help().to_string();
    assert!(help.contains("turnhop [OPTIONS]"));
    assert!(help.contains("manual Turnhop update instructions"));
    let stock = command_for_package(None);
    assert_eq!(stock.get_bin_name(), Some("codex"));
    assert_eq!(stock.get_version(), Some(env!("CARGO_PKG_VERSION")));
}

#[test]
fn retired_command_names_require_an_explicit_root_prompt() {
    for name in ["cloud", "cloud-tasks", "apply", "a"] {
        for args in [
            vec!["codex", name],
            vec!["codex", name, "--help"],
            vec!["codex", name, "exec", "work"],
            vec!["codex", "--remote", "cloud", name, "exec", "--help"],
        ] {
            assert_eq!(
                try_parse_from(args).unwrap_err().kind(),
                clap::error::ErrorKind::InvalidSubcommand,
            );
        }
        let cli =
            try_parse_from(["codex", "--remote", "cloud", "--", name]).expect("explicit prompt");
        assert_eq!(cli.interactive.prompt.as_deref(), Some(name));
    }
}

#[test]
fn preserves_scoped_overrides_and_forwarded_arguments() {
    let mut cli = try_parse_from([
        "codex",
        "--config=features.unified_exec=true",
        "--disable",
        "unified_exec",
        "mcp",
        "-cmodel=example",
        "add",
        "example",
        "-c",
        "features.unified_exec=true",
        "--",
        "program",
        "-c",
        "payload",
    ])
    .expect("parse");
    assert_eq!(
        cli.config_overrides.raw_overrides,
        [
            "features.unified_exec=true",
            "model=example",
            "features.unified_exec=true"
        ]
    );
    super::expand_flags(&mut cli).expect("expand");
    let Some(Subcommand::Mcp(mut mcp)) = cli.subcommand else {
        panic!("expected mcp");
    };
    crate::prepend_config_flags(&mut mcp.config_overrides, cli.config_overrides);
    assert_eq!(
        mcp.config_overrides.raw_overrides,
        [
            "features.unified_exec=true",
            "model=example",
            "features.unified_exec=true",
            "features.unified_exec=false",
            "features.unified_exec=true"
        ]
    );
    let McpSubcommand::Add(add) = mcp.subcommand else {
        panic!("expected add");
    };
    assert_eq!(
        add.transport_args.stdio.expect("stdio transport").command,
        ["program", "-c", "payload"],
    );
}

#[test]
fn fork_keeps_explicit_overrides_in_a_single_prefix_for_usage_counting() {
    let mut cli = try_parse_from([
        "codex",
        "--disable",
        "unified_exec",
        "fork",
        "--last",
        "-c",
        "model=example",
    ])
    .expect("parse");
    cli.interactive.shared.override_usage =
        codex_utils_cli::OverrideUsage::capture(&cli.config_overrides).expect("capture");
    super::expand_flags(&mut cli).expect("expand");
    let Some(Subcommand::Fork(fork)) = cli.subcommand else {
        panic!("expected fork");
    };
    let tui = crate::finalize_fork_interactive(
        cli.interactive,
        cli.config_overrides,
        fork.session_id,
        fork.last,
        fork.all,
        fork.config_overrides.0,
    );
    assert_eq!(tui.shared.override_usage.explicit_entries(), 1);
    assert_eq!(
        tui.config_overrides.raw_overrides,
        ["model=example", "features.unified_exec=false"]
    );
}

#[test]
fn legacy_daemon_can_replay_saved_toggles_on_the_control_socket() {
    for (listen, accepted) in [("unix://", true), ("unix://other.sock", false)] {
        let args = [
            "codex",
            "app-server",
            "--listen",
            listen,
            "-c",
            "features.retired_toggle=true",
        ];
        let cli = try_parse_from(args).unwrap();
        let Some(Subcommand::AppServer(server)) = cli.subcommand else {
            panic!("expected app-server");
        };
        let result = super::validate_server_overrides(&server, &cli.config_overrides);
        assert_eq!(result.is_ok(), accepted);
    }
}
