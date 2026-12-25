
unsafe extern "C" {
    pub safe fn fang_https_context_alpn_h2(chain: &[u8], key: &[u8], error: &mut i32) -> u64;
    pub safe fn fang_https_handshake_step(handle: u64) -> i32;
    pub safe fn fang_https_read_step(handle: u64, data: &mut [u8]) -> i32;
    pub safe fn fang_https_write_step(handle: u64, data: &[u8]) -> i32;
    pub safe fn fang_https_shutdown_step(handle: u64) -> i32;
    pub safe fn fang_https_pending(handle: u64) -> i32;
}
