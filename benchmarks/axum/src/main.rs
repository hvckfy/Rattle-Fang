use std::{
    io::{self, Read},
    net::{Ipv4Addr, SocketAddr},
    time::Duration,
};

use axum::{Router, http::header::CONTENT_TYPE, routing::get};
use tokio::{net::TcpSocket, runtime::Runtime, task::spawn_blocking};

// Match the default of Fang and the kernel limit that Go uses. Tokio asks for 1,024.
const LISTEN_BACKLOG: u32 = 4096;

fn wait_ms() -> io::Result<u64> {
    let mut args = std::env::args().skip(1);
    match (args.next().as_deref(), args.next()) {
        (None, None) | (Some("--wait-ms=0"), None) => Ok(0),
        (Some("--wait-ms=1"), None) => Ok(1),
        (Some("--wait-ms=20"), None) => Ok(20),
        (Some("--wait-ms=100"), None) => Ok(100),
        _ => Err(io::Error::new(io::ErrorKind::InvalidInput, "expected --wait-ms=0, 1, 20 or 100")),
    }
}

async fn serve(delay: u64) -> io::Result<()> {
    let app = if delay == 0 {
        Router::new()
            .route("/plaintext", get(async || "Hello, World!"))
            .route(
                "/json",
                get(async || {
                    (
                        [(CONTENT_TYPE, "application/json")],
                        r#"{"message":"Hello, World!"}"#,
                    )
                }),
            )
    } else {
        let duration = Duration::from_millis(delay);
        Router::new()
            .route("/plaintext", get(move || async move {
                tokio::time::sleep(duration).await;
                "Hello, World!"
            }))
            .route("/json", get(move || async move {
                tokio::time::sleep(duration).await;
                ([(CONTENT_TYPE, "application/json")], r#"{"message":"Hello, World!"}"#)
            }))
    };
    let socket = TcpSocket::new_v4()?;
    socket.bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0)))?;
    let listener = socket.listen(LISTEN_BACKLOG)?;
    println!("READY {}", listener.local_addr()?.port());
    // The supervisor closes stdin after all clients disconnect.
    let stopped = spawn_blocking(|| io::stdin().read(&mut [0]));
    axum::serve(listener, app)
        .with_graceful_shutdown(async {
            let _ = stopped.await;
        })
        .await
}

fn main() -> io::Result<()> {
    let delay = wait_ms()?;
    Runtime::new()?.block_on(serve(delay))
}
