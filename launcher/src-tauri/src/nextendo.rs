//! Player-initiated Nextendo sign-in. Only the account name crosses the webview boundary.
use crate::commands::AppState;
use crate::proto::{http, oauth, tokens};
use reqwest::{Client, RequestBuilder, Url};
use serde_json::Value;
use std::{fs, path::Path, time::Duration};
use tauri::State;
use tokio::net::TcpListener;

const ORIGIN: &str = "https://nextendo.network";
// Public desktop app identifier; release builders may supply their own Nextendo registration.
const CLIENT_ID: &str = match option_env!("KALAMAR_NEXTENDO_CLIENT_ID") {
    Some(id) => id,
    None => "nxc_8teyYl1SXy_t",
};
const CALLBACK: &str = "http://127.0.0.1:47823/callback";
type Result<T> = std::result::Result<T, &'static str>;

fn client() -> Result<Client> {
    http::install_crypto();
    Client::builder().https_only(true).redirect(reqwest::redirect::Policy::none())
        .user_agent(http::USER_AGENT).timeout(Duration::from_secs(20)).build().map_err(|_| "network")
}

async fn json(request: RequestBuilder) -> Result<Value> {
    let mut response = request.header("X-Nextendo-Client-Id", CLIENT_ID).header("Accept", "application/json")
        .send().await.map_err(|_| "network")?;
    let status = response.status();
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| "network")? {
        if bytes.len() + chunk.len() > 65536 { return Err("reply"); }
        bytes.extend_from_slice(&chunk);
    }
    let body = serde_json::from_slice::<Value>(&bytes);
    if !status.is_success() {
        return Err(if body.as_ref().ok().and_then(|v| v["error"].as_str()) == Some("invalid_grant") {
            "expired"
        } else if status.is_server_error() { "network" } else { "refused" });
    }
    body.map_err(|_| "reply")
}

async fn exchange(client: &Client, fields: &[(&str, &str)]) -> Result<(String, String)> {
    let mut url = Url::parse(ORIGIN).expect("fixed HTTPS origin");
    url.query_pairs_mut().append_pair("client_id", CLIENT_ID).extend_pairs(fields.iter().copied());
    let request = client.post(format!("{ORIGIN}/api/oauth/token"))
        .header("Content-Type", "application/x-www-form-urlencoded").body(url.query().unwrap_or_default().to_owned());
    let reply = json(request).await?;
    let token = |key: &str| reply[key].as_str().filter(|s| !s.is_empty() && s.len() <= 8192
        && s.bytes().all(|b| b.is_ascii_graphic())).map(str::to_owned).ok_or("reply");
    Ok((token("access_token")?, token("refresh_token")?))
}

async fn username(client: &Client, access: &str) -> Result<String> {
    let reply = json(client.get(format!("{ORIGIN}/api/oauth/userinfo")).bearer_auth(access)).await?;
    reply["username"].as_str().map(str::trim).filter(|s| !s.is_empty() && s.len() <= 256
        && !s.chars().any(char::is_control)).map(str::to_owned).ok_or("reply")
}

// Serialize token rotation, linking and removal, including across launcher processes.
fn lock(dir: &Path) -> Result<fs::File> {
    fs::create_dir_all(dir).map_err(|_| "storage")?;
    let file = fs::File::options().read(true).write(true).create(true).truncate(false)
        .open(dir.join("account.lock")).map_err(|_| "storage")?;
    file.try_lock().map_err(|_| "busy")?;
    Ok(file)
}

fn saved(dir: &Path) -> Result<Option<tokens::Session>> {
    if !tokens::path(dir).try_exists().map_err(|_| "storage")? { return Ok(None); }
    tokens::load(dir).map(Some).ok_or("storage")
}

fn forget(dir: &Path) -> Result<()> {
    match fs::remove_file(tokens::path(dir)) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(_) => Err("storage"),
    }
}

#[tauri::command]
pub fn nextendo_status(state: State<'_, AppState>) -> Result<Option<String>> {
    Ok(saved(&state.data_dir.join("nextendo"))?.map(|s| s.display_name))
}

async fn sign_in(dir: &Path) -> Result<String> {
    let _lock = lock(dir)?;
    let listener = TcpListener::bind("127.0.0.1:47823").await.map_err(|_| "port")?;
    let (verifier, challenge) = oauth::pkce().map_err(|_| "browser")?;
    let (state, _) = oauth::pkce().map_err(|_| "browser")?;
    let mut url = Url::parse(&format!("{ORIGIN}/oauth/authorize")).expect("fixed HTTPS URL");
    url.query_pairs_mut().extend_pairs([
        ("client_id", CLIENT_ID), ("redirect_uri", CALLBACK), ("response_type", "code"),
        ("scope", "identity friends game.matchmaking"), ("code_challenge", &challenge),
        ("code_challenge_method", "S256"), ("state", &state),
    ]);
    oauth::open_browser(url.as_str()).map_err(|_| "browser")?;
    let code = tokio::time::timeout(Duration::from_secs(180), oauth::wait_code(&listener, "/callback", &state))
        .await.map_err(|_| "timeout")?.map_err(|_| "refused")?;
    drop(listener);
    let client = client()?;
    let (access_token, refresh_token) = exchange(&client, &[("grant_type", "authorization_code"),
        ("code", &code), ("code_verifier", &verifier), ("redirect_uri", CALLBACK)]).await?;
    let name = username(&client, &access_token).await?;
    let session = tokens::Session { access_token, refresh_token, provider: "nextendo".into(),
        user_id: String::new(), display_name: name.clone(), access_expires_at: None, refresh_expires_at: None };
    tokens::save(dir, &session).map_err(|_| "storage")?;
    Ok(name)
}

#[tauri::command]
pub async fn nextendo_login(state: State<'_, AppState>) -> Result<String> {
    sign_in(&state.data_dir.join("nextendo")).await
}

async fn refreshed(dir: &Path) -> Result<tokens::Session> {
    let _lock = lock(dir)?;
    let mut session = saved(dir)?.ok_or("expired")?;
    let client = client()?;
    let rotation = exchange(&client, &[("grant_type", "refresh_token"), ("refresh_token", &session.refresh_token)]).await;
    if matches!(rotation, Err("expired")) { forget(dir)?; }
    (session.access_token, session.refresh_token) = rotation?;
    // Persist rotating tokens before any further network operation.
    tokens::save(dir, &session).map_err(|_| "storage")?;
    let name = username(&client, &session.access_token).await?;
    if name != session.display_name {
        session.display_name.clone_from(&name);
        tokens::save(dir, &session).map_err(|_| "storage")?;
    }
    Ok(session)
}

#[tauri::command]
pub async fn nextendo_verify(state: State<'_, AppState>) -> Result<String> {
    Ok(refreshed(&state.data_dir.join("nextendo")).await?.display_name)
}

// The installer writes this receipt beside the launcher when the local engine is ready.
#[derive(serde::Deserialize)]
struct Installation {
    kalamar: std::path::PathBuf,
    work: std::path::PathBuf,
}

fn plaza_root() -> Option<(std::path::PathBuf, Installation)> {
    let root = std::env::current_exe().ok()?.parent()?.to_owned();
    let install: Installation = serde_json::from_slice(&fs::read(root.join("installation.json")).ok()?).ok()?;
    (install.kalamar.is_absolute() && install.work.is_absolute()
        && install.kalamar.join("tools/python/python.exe").is_file()
        && root.join("bridge/testar_conta_no_jogo.py").is_file()
        && install.work.join("build/splat3.exe").is_file()).then_some((root, install))
}

#[tauri::command]
pub fn nextendo_plaza_available() -> bool { plaza_root().is_some() }

#[tauri::command]
pub async fn nextendo_plaza(state: State<'_, AppState>) -> Result<()> {
    use crate::{launch::RunState, online};
    use std::io::Write;
    use std::process::{Command, Stdio};
    let (root, install) = plaza_root().ok_or("install")?;
    let selected = || online::load(&state.data_dir).provider_id() == online::NEXTENDO;
    if !selected() { return Err("provider"); }
    if state.game.status().state == RunState::Running || state.game2.status().state == RunState::Running {
        return Err("busy");
    }
    let dir = state.data_dir.join("nextendo");
    let _game_lock = lock(&dir.join("play"))?;
    let session = match refreshed(&dir).await {
        Err("expired") => {
            sign_in(&dir).await?;
            saved(&dir)?.ok_or("expired")?
        }
        other => other?,
    };
    if !selected() { return Err("provider"); }
    tauri::async_runtime::spawn_blocking(move || {
        let log = fs::File::create(install.work.join("launcher-plaza.log")).map_err(|_| "storage")?;
        let mut command = Command::new(install.kalamar.join("tools/python/python.exe"));
        command.args(["-E", "-s", "-B", "-u", "-X", "utf8"]).arg(root.join("bridge/testar_conta_no_jogo.py"))
            .args(["--jogar", "--launcher"]).current_dir(root).stdin(Stdio::piped())
            .stdout(Stdio::from(log.try_clone().map_err(|_| "storage")?)).stderr(Stdio::from(log));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut game = command.spawn().map_err(|_| "install")?;
        let sent = game.stdin.take().ok_or("game")?.write_all(session.access_token.as_bytes());
        let status = game.wait().map_err(|_| "game")?;
        if sent.is_err() || !status.success() { return Err("game"); }
        Ok(())
    }).await.map_err(|_| "game")?
}

#[tauri::command]
pub fn nextendo_disconnect(state: State<'_, AppState>) -> Result<()> {
    let dir = state.data_dir.join("nextendo");
    let _lock = lock(&dir)?;
    forget(&dir)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn logout_and_rotation_cannot_overlap() {
        let dir = std::env::temp_dir().join(format!("klm-nextendo-test-{}", std::process::id()));
        let guard = lock(&dir).unwrap();
        assert_eq!(lock(&dir).unwrap_err(), "busy");
        assert!(saved(&dir).unwrap().is_none());
        drop(guard);
        forget(&dir).unwrap();
        fs::remove_file(dir.join("account.lock")).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
