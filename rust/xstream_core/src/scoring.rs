//! Deterministic magnet candidate scoring shared by sync and search.
//!
//! Ported from `TitleSyncSink._score_magnet` in `scrapers/v2/sinks.py`.

/// Whether a magnet candidate originates from a curated HD source (`hhd800` / `+++`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum MagnetSource {
    /// Standard torrent upload.
    Standard,
    /// Curated `hhd800` / `+++` / `4k688` HD source (receives priority bonus).
    Hhd800,
}

/// Inputs required to score a single magnet candidate.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MagnetMetrics<'a> {
    /// Resolution tag string (e.g. `"[FHD]"`, `"[4K]"`, `"720p"`, `""`).
    pub resolution: &'a str,
    /// Size label (e.g. `"9.4GB"`, `"2.2gb"`, `""`).
    pub size: &'a str,
    /// Reported seeder count.
    pub seed: i64,
    /// Whether the candidate is from a curated HD source.
    pub source: MagnetSource,
}

/// Priority bonus awarded to curated `hhd800` / `+++` HD releases.
const HHD800_BONUS: f64 = 1000.0;

/// Computes the deterministic ranking score for a magnet candidate.
///
/// Higher scores sort first. Resolution tiers check VR tags before generic
/// `"4k"` because `"[4KVR]"` contains `"4k"` as a substring.
pub fn score_magnet(metrics: &MagnetMetrics<'_>) -> f64 {
    let res = metrics.resolution;
    let res_score = if res.contains("[8KVR]") {
        700.0
    } else if res.contains("[4KVR]") {
        650.0
    } else if res.contains("[4K]") || res.to_lowercase().contains("4k") {
        600.0
    } else if res.contains("[FHDC]") {
        500.0
    } else if res.contains("[FHD]") {
        400.0
    } else if res.contains("1080p") {
        300.0
    } else if res.contains("[HD]") {
        200.0
    } else if res.contains("720p") {
        100.0
    } else {
        0.0
    };

    let size_mb = if metrics.size.is_empty() {
        0.0
    } else {
        let stripped = metrics.size.to_lowercase().replace("gb", "");
        stripped.trim().parse::<f64>().map_or(0.0, |gb| gb * 1024.0)
    };

    let hhd800_bonus = match metrics.source {
        MagnetSource::Hhd800 => HHD800_BONUS,
        MagnetSource::Standard => 0.0,
    };

    #[expect(
        clippy::as_conversions,
        clippy::cast_precision_loss,
        reason = "seeder counts are small integers well within exact f64 range"
    )]
    let seed_f = metrics.seed as f64;

    res_score + hhd800_bonus + seed_f + size_mb / 100.0
}

/// Whether a magnet candidate meets the minimum-resolution policy
/// (>=1080p only, user directive 2026-12-10).
///
/// Explicit sub-1080p tags (`720p`, `[HD]`, `[HD/720p]`) are always
/// rejected, even for curated HD sources. Known >=1080p tiers pass
/// (the same tiers `score_magnet` ranks at 300+). An untagged
/// candidate passes only when it comes from a curated HD source
/// (`hhd800` / `+++`), whose releases are trusted >=1080p encodes;
/// untagged standard uploads are rejected as unverifiable.
pub fn meets_min_resolution(resolution: &str, source: MagnetSource) -> bool {
    if resolution.to_lowercase().contains("720p") || resolution.contains("[HD]") {
        return false;
    }
    let res_score_tier = resolution.contains("[8KVR]")
        || resolution.contains("[4KVR]")
        || resolution.contains("[4K]")
        || resolution.to_lowercase().contains("4k")
        || resolution.contains("[FHDC]")
        || resolution.contains("[FHD]")
        || resolution.contains("1080p");
    res_score_tier || matches!(source, MagnetSource::Hhd800)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hd_selection_parity() {
        let hhd_fhd = MagnetMetrics {
            resolution: "[FHD]",
            size: "6.0GB",
            seed: 50,
            source: MagnetSource::Hhd800,
        };
        let vr_8k = MagnetMetrics {
            resolution: "[8KVR]",
            size: "12.0GB",
            seed: 10,
            source: MagnetSource::Standard,
        };
        let four_k = MagnetMetrics {
            resolution: "[4K]",
            size: "10.0GB",
            seed: 10,
            source: MagnetSource::Standard,
        };
        let plain_fhd = MagnetMetrics {
            resolution: "[FHD]",
            size: "6.0GB",
            seed: 50,
            source: MagnetSource::Standard,
        };

        assert!(score_magnet(&hhd_fhd) > score_magnet(&vr_8k));
        assert!(score_magnet(&vr_8k) > score_magnet(&four_k));
        assert!(score_magnet(&four_k) > score_magnet(&plain_fhd));
    }

    #[test]
    fn min_resolution_policy() {
        let std = MagnetSource::Standard;
        let hd = MagnetSource::Hhd800;
        // Known >=1080p tags pass regardless of source.
        for res in ["[FHD]", "[FHDC]", "[4K]", "1080p", "[4KVR]", "4k"] {
            assert!(meets_min_resolution(res, std), "{res} must pass");
        }
        // Explicit sub-1080p tags fail even for curated sources.
        for res in ["720p", "[HD]", "[HD/720p]", "[MP4/720p]"] {
            assert!(!meets_min_resolution(res, std), "{res} must fail");
            assert!(!meets_min_resolution(res, hd), "{res} must fail even curated");
        }
        // Untagged: only curated HD sources pass.
        assert!(!meets_min_resolution("", std));
        assert!(meets_min_resolution("", hd));
    }

    #[test]
    fn invalid_size_defaults_to_zero_mb() {
        let m = MagnetMetrics {
            resolution: "[HD]",
            size: "unknown",
            seed: 12,
            source: MagnetSource::Standard,
        };
        assert!((score_magnet(&m) - 212.0).abs() < f64::EPSILON);
    }
}
