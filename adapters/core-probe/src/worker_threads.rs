//! Bounded work sharing inside the single Windows Job Object.
use std::sync::atomic::{AtomicUsize, Ordering};

pub(super) fn count() -> usize {
    configured("OURNOTES_WORKER_THREADS").unwrap_or(1)
}

pub(super) fn arena_count() -> usize {
    configured("OURNOTES_ARENA_THREADS").unwrap_or_else(count)
}

fn configured(name:&str) -> Option<usize> {
    std::env::var(name)
        .ok()
        .and_then(|value| value.parse::<usize>().ok())
        .map(|n|n.clamp(1, 8))
}

pub(super) fn for_each(len: usize, threads: usize, work: impl Fn(usize) + Sync) {
    if threads <= 1 || len <= 1 {
        (0..len).for_each(work);
        return;
    }
    let next = AtomicUsize::new(0);
    let run = || {
        loop {
            let index = next.fetch_add(1, Ordering::Relaxed);
            if index >= len { break; }
            work(index);
        }
    };
    std::thread::scope(|scope| {
        for _ in 1..threads.min(len) {
            scope.spawn(&run);
        }
        run();
    });
}
