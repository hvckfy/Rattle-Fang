use std::{
    io::{self, Read},
    net::{Ipv4Addr, SocketAddr},
};

use axum::{Router, http::header::CONTENT_TYPE, routing::get};
use tokio::{net::TcpSocket, runtime::Runtime, task::spawn_blocking};

// Match the default of Fang and the kernel limit that Go uses. Tokio asks for 1,024.
const LISTEN_BACKLOG: u32 = 4096;

async fn serve() -> io::Result<()> {
    let app = Router::new()
        .route("/plaintext", get(async || "Hello, World!"))
        .route(
            "/json",
            get(async || {
                (
                    [(CONTENT_TYPE, "application/json")],
                    r#"{"message":"Hello, World!"}"#,
                )
            }),
        );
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
    Runtime::new()?.block_on(serve())
}
