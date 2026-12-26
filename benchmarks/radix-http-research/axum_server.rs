// Stock public Axum 0.8.9 API, pinned original Cargo dependencies.
// Same registered common corpus/handler IDs as the Fang research fixture.
// A custom fallback only matches the nondefault Fang miss body for 404/405.
use std::{
    io::{self, Read},
    net::{Ipv4Addr, SocketAddr},
};
use axum::{Router, body::Body, http::StatusCode, response::Response, routing::{get, post}};
use tokio::{net::TcpSocket, runtime::Runtime, task::spawn_blocking};

const LISTEN_BACKLOG: u32 = 4096;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Case { Literal, Param, Wild, PathMiss, MethodMiss, Semantics }

fn args() -> io::Result<(Case, usize)> {
    let mut case = None;
    let mut count = None;
    for word in std::env::args().skip(1) {
        if case.is_none() {
            case = match word.as_str() {
                "--case=literal" => Some(Case::Literal),
                "--case=param" => Some(Case::Param),
                "--case=wild" => Some(Case::Wild),
                "--case=404" => Some(Case::PathMiss),
                "--case=405" => Some(Case::MethodMiss),
                "--case=semantics" => Some(Case::Semantics),
                _ => None,
            };
            if case.is_some() { continue; }
        }
        if count.is_none() {
            count = match word.as_str() {
                "--count=2" => Some(2),
                "--count=50" => Some(50),
                "--count=200" => Some(200),
                "--count=1000" => Some(1000),
                _ => None,
            };
            if count.is_some() { continue; }
        }
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let Some(case) = case else { return Err(io::ErrorKind::InvalidInput.into()); };
    let Some(count) = count else { return Err(io::ErrorKind::InvalidInput.into()); };
    if case == Case::Semantics && count != 2 { return Err(io::ErrorKind::InvalidInput.into()); }
    Ok((case, count))
}

fn response(status: StatusCode, body: Vec<u8>) -> Response {
    Response::builder().status(status).body(Body::from(body)).unwrap()
}

fn answer(id: usize) -> Response {
    response(StatusCode::OK, vec![(id >> 8) as u8, id as u8])
}

fn add(router: Router, is_post: bool, path: &str, id: usize) -> Router {
    if is_post {
        router.route(path, post(move || async move { answer(id) }))
    } else {
        router.route(path, get(move || async move { answer(id) }))
    }
}

fn build(case: Case, count: usize) -> Router {
    let mut router = Router::new();
    if case == Case::Semantics {
        // Keep stock fallback behavior here; these rows are never timed.
        return add(add(router, false, "/api/focus/{id}", 1), true, "/api/focus/fixed", 2);
    }
    let is_post = case == Case::MethodMiss;
    router = add(router, is_post, "/api/focus/fixed", 1);
    let second = if case == Case::Wild { "/api/focus/{*tail}" } else { "/api/focus/{id}" };
    router = add(router, is_post, second, 2);
    for id in 3..=count {
        router = add(router, is_post, &format!("/api/item/{id}"), id);
    }
    // Fang's stock 404/405 have a nonempty body but no Content-Type.
    // Configure the same application semantics for these two timed cases.
    // MethodRouter supplies the actual sole POST Allow on a method miss.
    if case == Case::PathMiss {
        router = router.fallback(|| async { response(StatusCode::NOT_FOUND, b"Not Found\n".to_vec()) });
    }
    if case == Case::MethodMiss {
        router = router.method_not_allowed_fallback(
            || async { response(StatusCode::METHOD_NOT_ALLOWED, b"Method Not Allowed\n".to_vec()) });
    }
    router
}

async fn serve(case: Case, count: usize) -> io::Result<()> {
    let app = build(case, count);
    let socket = TcpSocket::new_v4()?;
    socket.bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0)))?;
    let listener = socket.listen(LISTEN_BACKLOG)?;
    println!("READY {}", listener.local_addr()?.port());
    let stopped = spawn_blocking(|| io::stdin().read(&mut [0]));
    axum::serve(listener, app).with_graceful_shutdown(async { let _ = stopped.await; }).await
}

fn main() -> io::Result<()> {
    let (case, count) = args()?;
    Runtime::new()?.block_on(serve(case, count))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_historical_param_plus_catchall_is_not_compatible() {
        let result = std::panic::catch_unwind(|| {
            add(add(Router::new(), false, "/api/focus/{id}", 1), false, "/api/focus/{*tail}", 2)
        });
        assert!(result.is_err());
    }
    #[test]
    fn common_tables_register_without_conflict() {
        for case in [Case::Literal,Case::Param,Case::Wild,Case::PathMiss,Case::MethodMiss] {
            for count in [2,50,200,1000] {
                let _ = build(case,count);
            }
        }
        let _ = build(Case::Semantics,2);
    }
}
