// Rust 侧被试：默认 target（x86_64-unknown-linux-gnu）动态链接 glibc。
// 只用 std，代表典型的 Rust CLI 交付物。
use std::collections::BTreeMap;

fn main() {
    let mut m: BTreeMap<&str, u32> = BTreeMap::new();
    for (k, v) in [("kylin", 11u32), ("uos", 25), ("deepin", 25), ("openkylin", 3)] {
        m.insert(k, v);
    }
    let sum: u32 = m.values().sum();
    let first = m.keys().next().copied().unwrap_or("-");
    println!("PROBE_RUST ok n={} first={} sum={}", m.len(), first, sum);
}
