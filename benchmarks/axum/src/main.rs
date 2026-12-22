use std::io::{self, Read};

use axum::{Router, http::header::CONTENT_TYPE, routing::get};
use tokio::{net::TcpListener, runtime::Runtime, task::spawn_blocking};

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
    let listener = TcpListener::bind("127.0.0.1:0").await?;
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
