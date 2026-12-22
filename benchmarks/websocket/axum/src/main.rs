use std::{
    io::{self, Read},
    net::{Ipv4Addr, SocketAddr},
    sync::Arc,
    time::Duration,
};
use axum::{
    Router,
    extract::{State, ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade, close_code}},
    http::{HeaderMap, StatusCode, header::ORIGIN},
    response::{IntoResponse, Response},
    routing::get,
};
use tokio::{
    net::TcpSocket, runtime::Runtime, sync::{Semaphore, watch}, task::spawn_blocking, time::timeout,
};

const MAX_SESSIONS: usize = 1024;
const MAX_MESSAGE: usize = 65536;
const IDLE_TIMEOUT: Duration = Duration::from_secs(30);
const WRITE_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Clone)]
struct Sessions {
    slots: Arc<Semaphore>,
    stop: watch::Receiver<bool>,
}

async fn echo(State(state): State<Sessions>, headers: HeaderMap, ws: WebSocketUpgrade) -> Response {
    if headers.contains_key(ORIGIN) {
        return StatusCode::FORBIDDEN.into_response();
    }
    if *state.stop.borrow() {
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    }
    let Ok(slot) = state.slots.try_acquire_owned() else {
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    };
    ws.read_buffer_size(4096)
        .write_buffer_size(0)
        .max_write_buffer_size(MAX_MESSAGE + 10)
        .max_frame_size(MAX_MESSAGE)
        .max_message_size(MAX_MESSAGE)
        .on_upgrade(move |socket| async move {
            let _slot = slot;
            session(socket, state.stop).await;
        })
}

async fn session(mut socket: WebSocket, mut stop: watch::Receiver<bool>) {
    loop {
        if *stop.borrow() {
            break;
        }
        let message = tokio::select! {
            _ = stop.changed() => break,
            message = timeout(IDLE_TIMEOUT, socket.recv()) => message,
        };
        match message {
            Ok(Some(Ok(message @ (Message::Text(_) | Message::Binary(_))))) => {
                if !matches!(timeout(WRITE_TIMEOUT, socket.send(message)).await, Ok(Ok(()))) {
                    return;
                }
            },
            // Tungstenite handles the control Pong response internally.
            Ok(Some(Ok(Message::Ping(_) | Message::Pong(_)))) => (),
            _ => return,
        }
    }
    let _ = timeout(WRITE_TIMEOUT, socket.send(Message::Close(Some(CloseFrame {
        code: close_code::AWAY,
        reason: "".into(),
    })))).await;
}

async fn serve() -> io::Result<()> {
    let (stop, receiver) = watch::channel(false);
    let slots = Arc::new(Semaphore::new(MAX_SESSIONS));
    let state = Sessions { slots: slots.clone(), stop: receiver };
    let app = Router::new()
        .route("/health", get(async || "ok"))
        .route("/echo", get(echo))
        .with_state(state);
    let socket = TcpSocket::new_v4()?;
    socket.bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0)))?;
    let listener = socket.listen(4096)?;
    println!("READY {}", listener.local_addr()?.port());
    let control = spawn_blocking(|| io::stdin().read(&mut [0]));
    axum::serve(listener, app).with_graceful_shutdown(async move {
        let _ = control.await;
        let _ = stop.send(true);
    }).await?;
    // Upgrades are independent tasks. Wait for all admitted sessions to release.
    let _ = timeout(Duration::from_secs(8), slots.acquire_many_owned(MAX_SESSIONS as u32))
        .await.map_err(|_| io::ErrorKind::TimedOut)?
        .map_err(|_| io::ErrorKind::Other)?;
    Ok(())
}

fn main() -> io::Result<()> {
    Runtime::new()?.block_on(serve())
}
