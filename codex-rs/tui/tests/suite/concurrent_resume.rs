//! Exercises session navigation through the real CLI while the model response is held open.

use super::focus_palette::PtyCodex;
use super::focus_palette::write_test_config;
use anyhow::Context;
use anyhow::Result;
use anyhow::ensure;
use codex_app_server_protocol::JSONRPCMessage;
use codex_protocol::ThreadId;
use codex_protocol::protocol::EventMsg;
use codex_rollout::RolloutRecorder;
use core_test_support::responses;
use core_test_support::streaming_sse::StreamingSseChunk;
use core_test_support::streaming_sse::start_streaming_sse_server;
use futures::SinkExt;
use futures::StreamExt;
use pretty_assertions::assert_eq;
use std::fs;
use std::io::Write;
use std::path::Path;
use std::process::Command;
use std::time::Duration;
use std::time::Instant;
use tokio::net::UnixListener;
use tokio::net::UnixStream;
use tokio::sync::oneshot;
use tokio_tungstenite::tungstenite::Message;

fn saved_session(home: &Path, cwd: &Path, timestamp: &str, preview: &str) -> Result<String> {
    let id = app_test_support::create_fake_rollout(
        home,
        timestamp,
        "2025-01-05T12:00:00Z",
        preview,
        Some("resume-test"),
        /*git_info*/ None,
    )?;
    // Place both sessions in the workspace shown by the in-app picker's default filter.
    let path = app_test_support::rollout_path(home, timestamp, &id);
    let rollout = fs::read_to_string(&path)?;
    let (header, history) = rollout.split_once('\n').context("missing rollout header")?;
    let mut header: serde_json::Value = serde_json::from_str(header)?;
    header["payload"]["cwd"] = serde_json::json!(cwd);
    fs::write(path, format!("{header}\n{history}"))?;
    Ok(id)
}

fn compose(terminal: &mut PtyCodex, text: &str) -> Result<()> {
    terminal.write_input(format!("\x1b[200~{text}\x1b[201~").as_bytes())?;
    terminal.wait_for_screen(text)
}

fn submit(terminal: &mut PtyCodex, text: &str) -> Result<()> {
    compose(terminal, text)?;
    terminal.write_input(b"\r")
}

fn send_prompt(terminal: &mut PtyCodex, name: &str, prompt: &str) -> Result<()> {
    // Wait for the status line after the rename command has left the composer.
    // Explicit names prevent automatic title generation from consuming a response.
    submit(terminal, &format!("/rename {name}"))?;
    compose(terminal, prompt)?;
    terminal.wait_for_screen(name)?;
    terminal.write_input(b"\r")
}

async fn wait_for_completion(path: &Path) -> Result<()> {
    loop {
        let (items, _, _) = RolloutRecorder::load_rollout_items(path).await?;
        if items
            .iter()
            .any(|item| matches!(item.event_msg(), Some(EventMsg::TurnComplete(_))))
        {
            return Ok(());
        }
        tokio::time::sleep(Duration::from_millis(/*millis*/ 20)).await;
    }
}

fn select_session(terminal: &mut PtyCodex, id: &str, label: &str) -> Result<()> {
    terminal.write_input(format!("\x1b[200~{id}\x1b[201~").as_bytes())?;
    terminal.wait_for_screen(&format!("Search: {id}"))?;
    terminal.wait_for_screen(label)?;
    terminal.write_input(b"\r")?;
    terminal.wait_for_session_title()
}

// The server can admit the turn before the TUI sees turn/started. Hold that
// notification and the ones after it, but let responses to picker RPCs through.
async fn hold_start_notification(
    listener: UnixListener,
    upstream: UnixStream,
    held: oneshot::Sender<()>,
    mut release: oneshot::Receiver<()>,
) -> Result<()> {
    let (connection, _) = listener.accept().await?;
    let mut client = tokio_tungstenite::accept_async(connection).await?;
    let (mut server, _) = tokio_tungstenite::client_async("ws://localhost/rpc", upstream).await?;
    let mut held = Some(held);
    let mut pending = Vec::new();
    loop {
        tokio::select! {
            frame = client.next() => {
                let Some(frame) = frame else { return Ok(()) };
                server.send(frame?).await?;
            }
            frame = server.next() => {
                let Some(frame) = frame else { return Ok(()) };
                let frame = frame?;
                if let Message::Text(text) = &frame
                    && let JSONRPCMessage::Notification(event) = serde_json::from_str(text)?
                {
                    if event.method == "turn/started" && let Some(held) = held.take() {
                        held.send(()).expect("test waiting for the first turn");
                        pending.push(frame);
                        continue;
                    }
                    if !pending.is_empty() {
                        pending.push(frame);
                        continue;
                    }
                }
                client.send(frame).await?;
            }
            result = &mut release, if !pending.is_empty() => {
                result?;
                for frame in pending.drain(..) {
                    client.send(frame).await?;
                }
            }
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resume_switches_before_turn_started_and_restores_its_background_result() -> Result<()> {
    check_navigation(Destination::Saved, SwitchAt::PendingStart).await
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resume_switches_during_a_live_turn_and_restores_its_background_result() -> Result<()> {
    check_navigation(Destination::Saved, SwitchAt::Streaming).await
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn new_starts_before_turn_started_and_restores_the_background_result() -> Result<()> {
    check_navigation(Destination::New, SwitchAt::PendingStart).await
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn new_starts_in_current_worktree_during_a_live_turn() -> Result<()> {
    check_navigation(Destination::New, SwitchAt::Streaming).await
}

#[derive(PartialEq, Eq)]
enum Destination {
    Saved,
    New,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum SwitchAt {
    PendingStart,
    Streaming,
}

fn resume_saved(tui: &mut PtyCodex, second: &str, switch_at: SwitchAt) -> Result<()> {
    submit(tui, "/resume")?;
    tui.wait_for_screen("Resume a previous session")?;
    tui.wait_for_screen("Second saved conversation")?;
    if switch_at == SwitchAt::PendingStart {
        select_session(tui, second, "Second saved conversation")?;
    } else {
        tui.write_input(b"\x1b")?;
        tui.wait_for_session_title()?;
        tui.wait_for_screen("First thread is working.")?;
        submit(tui, &format!("/resume {second}"))?;
    }
    tui.wait_for_screen("Second saved conversation")?;
    ensure!(
        !tui.screen_contains("Resume a previous session"),
        "still in the picker"
    );
    Ok(())
}

fn start_new(tui: &mut PtyCodex, first: &str, switch_at: SwitchAt) -> Result<()> {
    match switch_at {
        SwitchAt::PendingStart => submit(tui, "/new")?,
        SwitchAt::Streaming => {
            submit(tui, "/new")?;
            tui.wait_for_screen("Use current Git worktree")?;
            tui.write_input(b"\x1b")?;
            tui.wait_for_screen("First thread is working.")?;
            submit(tui, "/new Destination task")?;
            tui.wait_for_screen("Use current Git worktree")?;
            tui.write_input(b"\r")?;
        }
    }
    // The command can still be echoed while the new session is being prepared.
    // Wait for its own thread ID before releasing the source turn or typing.
    let deadline = Instant::now() + Duration::from_secs(/*secs*/ 30);
    loop {
        tui.read_output(Duration::from_millis(/*millis*/ 50))?;
        tui.ensure_running()?;
        let screen = tui.screen_contents();
        if !screen.contains(first)
            && screen
                .split_whitespace()
                .any(|word| ThreadId::from_string(word).is_ok())
        {
            return Ok(());
        }
        ensure!(
            Instant::now() < deadline,
            "missing fresh thread ID: {screen}"
        );
    }
}

async fn check_navigation(destination: Destination, switch_at: SwitchAt) -> Result<()> {
    let prompt = "Keep this turn running";
    let other_prompt = "Respond on the second thread";
    let follow_up = "Reply again on the original thread";
    let workspace = tempfile::tempdir()?;
    let cwd = workspace.path().canonicalize()?;
    let new_in_worktree = destination == Destination::New && switch_at == SwitchAt::Streaming;
    if new_in_worktree {
        let status = Command::new("git")
            .args(["init", "-q"])
            .arg(&cwd)
            .status()?;
        ensure!(status.success(), "initialize test repository");
    }
    let home = tempfile::tempdir_in("/tmp")?;
    write_test_config(home.path(), &cwd)?;
    let (release, gate) = oneshot::channel();
    let (model, _completions) = start_streaming_sse_server(vec![
        vec![
            StreamingSseChunk {
                gate: None,
                body: responses::sse(vec![
                    responses::ev_response_created("running"),
                    responses::ev_message_item_added("message", ""),
                    responses::ev_output_text_delta("First thread is working."),
                ]),
            },
            StreamingSseChunk {
                gate: Some(gate),
                body: responses::sse(vec![
                    responses::ev_assistant_message(
                        "message",
                        "First thread finished in the background.",
                    ),
                    responses::ev_completed("running"),
                ]),
            },
        ],
        vec![StreamingSseChunk {
            gate: None,
            body: responses::sse(vec![
                responses::ev_response_created("other"),
                responses::ev_assistant_message("other-message", "Second thread replied."),
                responses::ev_completed("other"),
            ]),
        }],
        vec![StreamingSseChunk {
            gate: None,
            body: responses::sse(vec![
                responses::ev_response_created("back"),
                responses::ev_assistant_message("back-message", "Original thread replied again."),
                responses::ev_completed("back"),
            ]),
        }],
    ])
    .await;
    let mut config = fs::OpenOptions::new()
        .append(true)
        .open(home.path().join("config.toml"))?;
    writeln!(
        config,
        "[model_providers.resume-test]\nname = 'Resume test'\nbase_url = '{}/v1'\nwire_api = 'responses'\nrequires_openai_auth = false\nsupports_websockets = false\n[tui]\nresume_cwd = 'current'\nstatus_line = ['thread-name', 'thread-id']",
        model.uri()
    )?;
    let timestamp = "2025-01-05T12-00-00";
    let first = saved_session(home.path(), &cwd, timestamp, "First saved conversation")?;
    let first_rollout = app_test_support::rollout_path(home.path(), timestamp, &first);
    let second = saved_session(
        home.path(),
        &cwd,
        "2025-01-05T13-00-00",
        "Second saved conversation",
    )?;
    let (held, start) = oneshot::channel();
    let (deliver, resume) = oneshot::channel();
    let mut relay = tokio::task::JoinSet::new();
    let mut server = None;
    let endpoint;
    let mut args = vec!["resume", "-c", "model_provider='resume-test'", &first];
    if switch_at == SwitchAt::PendingStart {
        let (daemon, _) =
            super::unix_daemon::start(home.path(), &["-c", "model_provider='resume-test'"]).await?;
        server = Some(daemon);
        let upstream = codex_app_server_client::app_server_control_socket_path(home.path())?;
        let socket = home.path().join("resume.sock");
        relay.spawn(hold_start_notification(
            UnixListener::bind(&socket)?,
            UnixStream::connect(upstream.as_path()).await?,
            held,
            resume,
        ));
        endpoint = format!("unix://{}", socket.display());
        args.extend(["--remote", &endpoint]);
    } else {
        args.push("--no-daemon");
    }
    let mut tui = PtyCodex::start_cli(&cwd, home, &args)?;
    tui.wait_for_startup()?;
    tui.wait_for_screen("First saved conversation")?;
    tui.wait_for_screen(&first)?;
    send_prompt(&mut tui, "Source task", prompt)?;
    let timeout = Duration::from_secs(/*secs*/ 10);
    if switch_at == SwitchAt::PendingStart {
        tokio::time::timeout(timeout, start).await??;
    } else {
        tui.wait_for_screen("First thread is working.")?;
    }
    tokio::time::timeout(timeout, model.wait_for_request_count(/*count*/ 1)).await?;

    match destination {
        Destination::Saved => resume_saved(&mut tui, &second, switch_at)?,
        Destination::New => start_new(&mut tui, &first, switch_at)?,
    }
    if switch_at == SwitchAt::PendingStart {
        deliver.send(()).expect("release turn notifications");
    }
    if new_in_worktree {
        tui.wait_for_screen("Destination task")?;
        submit(&mut tui, other_prompt)?;
    } else {
        send_prompt(&mut tui, "Destination task", other_prompt)?;
    }
    tui.wait_for_screen("Second thread replied.")?;
    release.send(()).expect("model response still pending");
    tokio::time::timeout(timeout, wait_for_completion(&first_rollout))
        .await
        .context("first turn did not complete while on the second thread")??;
    tui.wait_for_screen("Destination task")?;
    if switch_at == SwitchAt::PendingStart {
        submit(&mut tui, "/resume Source task")?;
    } else {
        submit(&mut tui, "/agents")?;
        // The heading changes with the pane width. Wait for the background task itself.
        tui.wait_for_screen("Source task")?;
        tui.write_input(b"o")?;
        tui.wait_for_screen("Resume a previous session")?;
        select_session(&mut tui, &first, "Source task")?;
    }
    tui.wait_for_screen("First thread finished in the background.")?;
    tui.wait_for_screen("Source task")?;
    tui.wait_for_screen(&first)?;
    compose(&mut tui, follow_up)?;
    tui.wait_for_screen(&format!("› {follow_up}"))?;
    tui.write_input(b"\r")?;
    tui.wait_for_screen("Original thread replied again.")?;
    ensure!(
        !tui.screen_contains("Second thread replied."),
        "mixed transcripts"
    );

    let requests = model.requests().await;
    assert_eq!(requests.len(), 3, "switching replayed a prompt");
    for (index, body) in requests.iter().enumerate() {
        let request: serde_json::Value = serde_json::from_slice(body)?;
        let inputs = request["input"].as_array().context("missing model input")?;
        let count = |text: &str| {
            let content = serde_json::json!([{"type": "input_text", "text": text}]);
            inputs
                .iter()
                .filter(|item| item["role"] == "user" && item["content"] == content)
                .count()
        };
        assert_eq!(count(prompt), usize::from(index != 1));
        assert_eq!(count(other_prompt), usize::from(index == 1));
        assert_eq!(count(follow_up), usize::from(index == 2));
        if index == 1 && destination == Destination::New {
            assert_eq!(count("First saved conversation"), 0);
            assert_eq!(count("Second saved conversation"), 0);
        }
    }
    if let Some(mut server) = server {
        server.kill().await?;
    }
    model.shutdown().await;
    Ok(())
}
