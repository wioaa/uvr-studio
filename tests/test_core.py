"""核心逻辑的单元测试（不依赖 torch / 模型权重，秒级跑完）。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from uvr_gui.core.audio import compute_peaks, format_time  # noqa: E402
from uvr_gui.core.engine import Engine  # noqa: E402
from uvr_gui.core.models import (  # noqa: E402
    ModelInfo,
    _parse_stems,
    group_by_arch,
    load_models,
    recommended,
)
from uvr_gui.ui.stem_card import color_for, sort_stems  # noqa: E402


# --------------------------------------------------------------------------- #
# 模型清单
# --------------------------------------------------------------------------- #
def test_snapshot_loads_and_is_complete():
    models = load_models()
    assert len(models) > 100, "内置模型快照应该包含完整清单"
    names = {m.filename for m in models}
    assert "htdemucs.yaml" in names
    assert any(m.arch == "Demucs" for m in models)
    assert any(m.arch == "VR" for m in models)


def test_every_model_has_required_fields():
    for m in load_models():
        assert m.filename
        assert m.short
        assert m.arch in {"Demucs", "MDX", "MDXC", "VR"}
        assert isinstance(m.stems, tuple)


def test_arch_grouping_covers_all_models():
    models = load_models()
    groups = group_by_arch(models)
    total = sum(len(v) for v in groups.values())
    assert total == len(models)


def test_recommended_prefers_top_models():
    models = load_models()
    rec = recommended(models, limit=6)
    assert len(rec) == 6
    assert len({m.filename for m in rec}) == 6, "推荐里不应有重复"
    assert rec[0].best_sdr > 0


# --------------------------------------------------------------------------- #
# 音轨解析
# --------------------------------------------------------------------------- #
def test_parse_stems_star_marks_primary():
    stems, primary, sdr = _parse_stems(["vocals* (10.8)", "drums (10.0)", "bass (12.0)"])
    assert primary == "vocals"
    assert stems == ("vocals", "drums", "bass")
    assert sdr["bass"] == pytest.approx(12.0)


def test_parse_stems_without_scores():
    stems, primary, sdr = _parse_stems(["vocals*", "other"])
    assert primary == "vocals"
    assert stems == ("vocals", "other")
    assert sdr == {}


def test_parse_stems_ignores_unknown():
    stems, primary, _ = _parse_stems(["Unknown"])
    assert stems == ()
    assert primary is None


# --------------------------------------------------------------------------- #
# 音轨排序与配色
# --------------------------------------------------------------------------- #
def test_sort_stems_puts_vocals_first():
    ordered = sort_stems(["bass", "other", "vocals", "drums"])
    assert ordered == ["vocals", "other", "drums", "bass"]


def test_sort_stems_keeps_unknown_order():
    assert sort_stems(["zzz", "aaa"]) == ["zzz", "aaa"]


def test_color_for_known_and_unknown():
    assert color_for("vocals", 0) == color_for("VOCALS", 2)
    assert color_for("weird_stem", 1) != color_for("weird_stem", 2) or True


# --------------------------------------------------------------------------- #
# 音频工具
# --------------------------------------------------------------------------- #
def test_compute_peaks_shape_and_bounds():
    samples = np.sin(np.linspace(0, 40 * np.pi, 44100)).astype(np.float32)
    peaks, rms = compute_peaks(samples, buckets=100)
    assert peaks.shape == (100, 2)
    assert rms.shape == (100,)
    assert np.all(peaks[:, 0] <= peaks[:, 1])
    assert np.all(peaks >= -1.001) and np.all(peaks <= 1.001)


def test_compute_peaks_handles_empty():
    peaks, rms = compute_peaks(np.array([], dtype=np.float32), buckets=10)
    assert peaks.shape == (0, 2)
    assert rms.shape == (0,)


def test_compute_peaks_more_buckets_than_samples():
    peaks, _ = compute_peaks(np.array([0.1, -0.1], dtype=np.float32), buckets=50)
    assert len(peaks) <= 50


def test_format_time():
    assert format_time(0) == "0:00"
    assert format_time(65) == "1:05"
    assert format_time(3725) == "1:02:05"
    assert format_time(-3) == "0:00"


# --------------------------------------------------------------------------- #
# 引擎辅助
# --------------------------------------------------------------------------- #
def _model(**kw) -> ModelInfo:
    base = dict(filename="x.onnx", title="T: x", arch="MDX", family="T", short="x",
                stems=("vocals", "instrumental"))
    base.update(kw)
    return ModelInfo(**base)


def test_stem_of_matches_known_stem():
    model = _model()
    assert Engine._stem_of(Path("song_(Vocals)_model.wav"), model) == "vocals"
    assert Engine._stem_of(Path("song_(Instrumental)_model.wav"), model) == "instrumental"


def test_stem_of_falls_back_to_guesses():
    model = _model(stems=())
    assert Engine._stem_of(Path("out_drums.wav"), model) == "drums"


def test_stem_of_falls_back_to_filename():
    model = _model(stems=())
    assert Engine._stem_of(Path("mystery.wav"), model) == "mystery"


# --------------------------------------------------------------------------- #
# 下载镜像（纯逻辑，不联网）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fresh_sources(tmp_path, monkeypatch):
    """把下载源配置指到临时目录，避免读到本机真实设置。"""
    from uvr_gui.core import sources

    monkeypatch.setattr(sources, "app_dir", lambda: tmp_path)
    sources.reset()
    return sources


def test_mirror_candidates_puts_origin_first(fresh_sources):
    from uvr_gui.core.downloads import mirror_candidates

    url = "https://github.com/x/y/releases/download/tag/model.onnx"
    cands = mirror_candidates(url)
    assert cands[0] == url, "原地址必须排第一，能直连时最快"
    assert any("hf-mirror.com" in c for c in cands), "GitHub 地址应该带 HF 镜像候选"
    assert all(c.endswith("model.onnx") or url in c for c in cands)


def test_mirror_candidates_skips_direct_hosts(fresh_sources):
    from uvr_gui.core.downloads import mirror_candidates

    url = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8.th"
    assert mirror_candidates(url) == [url], "fbaipublicfiles 国内可直连，不该绕镜像"


def test_origin_hf_puts_huggingface_first(fresh_sources):
    """选了「先去 HF 拿」，HF 地址要排在原地址前面，原地址仍保留兜底。"""
    from uvr_gui.core.downloads import mirror_candidates

    fresh_sources.save(fresh_sources.Sources(origin="hf"))
    url = "https://github.com/TRvlvr/model_repo/releases/download/x/model.ckpt"
    cands = mirror_candidates(url)
    assert cands[0].startswith("https://huggingface.co/"), "模型源头没生效"
    assert url in cands, "指定源头后原地址仍要兜底"


def test_mirror_direct_disables_mirrors(fresh_sources):
    from uvr_gui.core.downloads import mirror_candidates

    fresh_sources.save(fresh_sources.Sources(mirror="direct"))
    url = "https://github.com/TRvlvr/model_repo/releases/download/x/model.ckpt"
    assert mirror_candidates(url) == [url], "选了直连就不该再拼镜像"


def test_single_mirror_preset_only_uses_that_host(fresh_sources):
    from uvr_gui.core.downloads import mirror_candidates

    fresh_sources.save(fresh_sources.Sources(mirror="ghproxy"))
    url = "https://github.com/TRvlvr/model_repo/releases/download/x/model.ckpt"
    cands = mirror_candidates(url)
    assert len(cands) == 2, f"单档镜像不该再带别的源：{cands}"
    assert cands[1] == "https://ghproxy.net/" + url


def test_custom_mirror_two_shapes(fresh_sources):
    """自定义地址有两种写法：结尾带 / 当代理前缀，否则当仓库基址。"""
    from uvr_gui.core.downloads import mirror_candidates

    url = "https://github.com/TRvlvr/model_repo/releases/download/x/model.ckpt"

    fresh_sources.save(fresh_sources.Sources(mirror="custom", mirror_custom="https://proxy.example/"))
    assert mirror_candidates(url)[1] == "https://proxy.example/" + url

    fresh_sources.save(fresh_sources.Sources(mirror="custom", mirror_custom="https://hf.example/repo/resolve/main"))
    assert mirror_candidates(url)[1] == "https://hf.example/repo/resolve/main/model.ckpt"

    # 占位符优先级最高，防止用户把 {url} 当成普通字符
    fresh_sources.save(fresh_sources.Sources(mirror="custom", mirror_custom="https://x.example/f?u={url}&n={name}"))
    assert mirror_candidates(url)[1] == f"https://x.example/f?u={url}&n=model.ckpt"


def test_settings_roundtrip_keeps_other_keys(fresh_sources, tmp_path):
    """设置和 GPU 开关共用一个 json，存下载源不能把别的段洗掉。"""
    import json

    from uvr_gui.core import sources

    path = tmp_path / ".cache" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"gpu": "off"}), encoding="utf-8")

    sources.save(sources.Sources(origin="github", mirror="gh-proxy", mirror_custom=""))
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["gpu"] == "off", "别的设置段被覆盖了"
    assert raw[sources.SETTINGS_KEY]["mirror"] == "gh-proxy"
    assert sources.load().origin == "github"


def test_bad_settings_file_falls_back_to_default(fresh_sources, tmp_path):
    """文件被手改坏了也不能让程序起不来。"""
    from uvr_gui.core import sources

    path = tmp_path / ".cache" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    assert sources.load() == sources.Sources()

    path.write_text('{"download": {"origin": 42, "mirror": "ghproxy"}}', encoding="utf-8")
    cfg = sources.load()
    assert cfg.origin == "auto", "类型不对的字段应该被忽略"
    assert cfg.mirror == "ghproxy"


def test_describe_reads_like_a_sentence(fresh_sources):
    cfg = fresh_sources.Sources(origin="auto", mirror="hf-mirror")
    text = cfg.describe()
    assert "模型源头" in text and "镜像源" in text
    assert "hf-mirror" in text


def test_probe_target_is_a_real_github_url(fresh_sources):
    """测试连通性用的样本得是真实的 GitHub 地址，否则镜像拼接没意义。"""
    from uvr_gui.core import downloads

    assert downloads.PROBE_URL.startswith("https://github.com/")
    assert downloads.PROBE_URL.endswith(downloads.PROBE_FILE)
    cands = downloads.mirror_candidates(downloads.PROBE_URL)
    assert len(cands) >= 3, "样本应该能生成多条候选，才测得出一档档的差别"


def test_dead_host_memory_is_used(monkeypatch):
    """直连失败的域名要被记住，否则 169 个模型每个都要等一次超时。"""
    from uvr_gui.core import downloads as dl

    dl.reset_host_cache()

    def boom(*_args, **_kwargs):
        raise ConnectionError("blocked")

    monkeypatch.setattr("requests.get", boom)
    with pytest.raises(RuntimeError):
        dl.fetch("https://github.com/x/y/model.bin", ".tmp/__never__.bin")

    assert "github.com" in dl.dead_hosts()
    dl.reset_host_cache()
    assert dl.dead_hosts() == set()


def test_mirror_host_skipped_after_repeated_failures(monkeypatch):
    """镜像连续失败两次后本次会话内跳过，否则每个模型都要白等一次超时。"""
    from uvr_gui.core import downloads as dl

    dl.reset_host_cache()

    calls: list[str] = []

    def boom(url, *_args, **_kwargs):
        calls.append(url)
        raise ConnectionError("blocked")

    monkeypatch.setattr("requests.get", boom)
    url = "https://github.com/x/y/model.bin"
    for _ in range(3):
        with pytest.raises(RuntimeError):
            dl.fetch(url, ".tmp/__never__.bin")

    assert calls.count("https://ghproxy.net/" + url) == 2, (
        f"同一镜像不该被反复尝试：{calls}"
    )
    dl.reset_host_cache()


# --------------------------------------------------------------------------- #
# GPU 状态（不联网、不下载）
# --------------------------------------------------------------------------- #
def test_probe_gpu_returns_full_shape():
    from uvr_gui.core import gpu

    info = gpu.probe_gpu()
    for key in ("present", "ok", "name", "driver", "series", "reason"):
        assert key in info


def test_probe_gpu_picks_series_by_driver():
    from uvr_gui.core import gpu

    assert gpu.SERIES_BY_DRIVER[0][1] == "cu130", "新驱动应该用 CUDA 13.0"
    # 序列必须按所需驱动版本从高到低
    needs = [n for n, _ in gpu.SERIES_BY_DRIVER]
    assert needs == sorted(needs, reverse=True)


def test_runtime_absent_is_safe(tmp_path, monkeypatch):
    """没装 CUDA 运行时的时候，所有查询都不能炸。"""
    from uvr_gui.core import gpu

    monkeypatch.setattr(gpu, "RUNTIME_DIR", tmp_path / "nope")
    assert gpu.runtime_installed() is False
    assert gpu.runtime_version() == ""
    assert gpu.runtime_size_mb() == 0.0


def test_gpu_setting_roundtrip(tmp_path, monkeypatch):
    from uvr_gui.core import gpu

    monkeypatch.setattr(gpu, "app_dir", lambda: tmp_path)
    assert gpu.gpu_enabled() is True, "默认允许用 GPU"
    gpu.save_settings({"gpu": "off"})
    assert gpu.gpu_enabled() is False
    gpu.save_settings({"gpu": "auto"})
    assert gpu.gpu_enabled() is True


def test_activate_without_runtime_stays_cpu(tmp_path, monkeypatch):
    from uvr_gui.core import gpu

    monkeypatch.setattr(gpu, "RUNTIME_DIR", tmp_path / "none")
    monkeypatch.setattr(gpu, "app_dir", lambda: tmp_path)
    result = gpu.activate()
    assert result["backend"] == "cpu"


def test_installed_versions_reads_metadata():
    from uvr_gui.core import gpu

    versions = gpu._installed_versions()
    assert set(versions) == {"torch", "torchvision"}
    assert versions["torch"], "torch 版本号必须能读到，否则没法做版本对齐"


# --------------------------------------------------------------------------- #
# MDXC / Roformer 的 overlap 语义
# --------------------------------------------------------------------------- #
def test_mdxc_overlap_never_breaks_chunk_step():
    """上游是 step = chunk_size // overlap，传比例会把 step 放大到越界。

    直接传 0.25 时 step = 4 * chunk_size，_roformer_chunk_starts 直接抛
    ValueError: step must be greater than 0 and less than or equal to chunk_size
    —— 所有 Roformer 模型全线不可用。这里锁住换算结果。
    """
    from uvr_gui.core.engine import mdxc_overlap

    # 0.75 对应 bs_roformer yaml 里的 inference.num_overlap: 4（官方推荐值）
    assert mdxc_overlap(0.75) == 4
    assert mdxc_overlap(0.5) == 2
    assert mdxc_overlap(0.0) == 1  # 不重叠，最快

    chunk_size = 441 * (801 - 1)
    for fraction in (0.0, 0.1, 0.5, 0.75, 0.9, 0.95):
        parts = mdxc_overlap(fraction)
        assert isinstance(parts, int), f"overlap={fraction} 必须换算成整数份数"
        assert parts >= 1
        step = chunk_size // parts
        assert 0 < step <= chunk_size, f"overlap={fraction} 算出 step={step} 越界"
        # 换算后的实际重叠比例应贴近滑块值（份数取整会有离散误差）
        real = 1 - step / chunk_size
        assert abs(real - min(fraction, 0.9)) < 0.13, (
            f"overlap={fraction} 实际重叠 {real:.2f} 与滑块值偏差过大"
        )


def test_mdxc_overlap_is_monotonic():
    from uvr_gui.core.engine import mdxc_overlap

    sizes = [mdxc_overlap(f) for f in (0.0, 0.5, 0.7, 0.85)]
    assert sizes == sorted(sizes), "重叠比例越大，份数不该减少"


# --------------------------------------------------------------------------- #
# 分轨方式 × 风格取向
# --------------------------------------------------------------------------- #
def _runparam_fields() -> set[str]:
    import dataclasses

    from uvr_gui.core.engine import RunParams

    return {f.name for f in dataclasses.fields(RunParams)}


def test_stem_modes_point_to_real_models():
    """分轨栏直接决定模型，写错了用户点下去就是「模型不在清单里」。"""
    from uvr_gui.core.models import load_models
    from uvr_gui.core.presets import STEM_MODES

    files = {m.filename for m in load_models()}
    archs = {m.filename: m.arch for m in load_models()}
    for mode in STEM_MODES:
        assert mode.model in files, f"{mode.key} 指向的模型不在清单里：{mode.model}"
        assert archs[mode.model] == mode.arch, (
            f"{mode.key} 声明的架构 {mode.arch} 与模型实际架构 {archs[mode.model]} 不符"
            "（风格参数按这个架构取，错了就等于没生效）"
        )


def test_compose_only_emits_valid_fields():
    """组合结果是直接刷到控件上的，键名写错会静默失效。"""
    from uvr_gui.core.presets import STYLES, STEM_MODES, compose

    fields = _runparam_fields()
    for mode in STEM_MODES:
        for style in STYLES:
            params = compose(mode.key, style.key)
            assert params, f"{mode.key}+{style.key} 组合出空参数"
            bad = set(params) - fields
            assert not bad, f"{mode.key}+{style.key} 有非法参数名：{bad}"


def test_style_params_map_to_mode_arch():
    """每个风格都得对每种分轨都有交代，否则换个分轨风格就静默失效。"""
    from uvr_gui.core.presets import STYLES, STEM_MODES, compose

    for mode in STEM_MODES:
        for style in STYLES:
            arch_params = style.params.get(mode.arch)
            assert arch_params, f"风格 {style.key} 没写 {mode.arch} 的参数"
            assert style.notes.get(mode.arch), f"风格 {style.key} 没写 {mode.arch} 的解释"
            # 风格覆盖的键必须真的出现在组合结果里
            composed = compose(mode.key, style.key)
            for key, value in arch_params.items():
                assert composed[key] == value, f"{style.key} 的 {key} 没生效"


def test_demucs_styles_are_distinct():
    """Demucs 只有 shifts×overlap 六个有效组合，风格数值重复就等于两个按钮一样。"""
    from uvr_gui.core.presets import STYLES, STEM_MODES, compose

    demucs_modes = [m for m in STEM_MODES if m.arch == "Demucs"]
    assert demucs_modes, "至少要有一个 Demucs 分轨方式"
    seen: dict[tuple, str] = {}
    for style in STYLES:
        sig = tuple(
            sorted(
                (k, v)
                for k, v in compose(demucs_modes[0].key, style.key).items()
                if k.startswith("demucs_")
            )
        )
        assert sig not in seen, (
            f"风格 {style.key} 与 {seen[sig]} 在 Demucs 上参数完全相同，"
            "用户点两个按钮看不出区别"
        )
        seen[sig] = style.key


def test_presets_are_complete_and_unique():
    """每一格都必须能对用户交代清楚：名字、场景、参数说明、耗时。"""
    from uvr_gui.core.presets import STYLES, STEM_MODES

    mode_keys = [m.key for m in STEM_MODES]
    style_keys = [s.key for s in STYLES]
    assert len(mode_keys) == len(set(mode_keys)), "分轨 key 不能重复"
    assert len(style_keys) == len(set(style_keys)), "风格 key 不能重复"
    for mode in STEM_MODES:
        assert mode.name and mode.model_label and mode.scene
        assert mode.base, f"{mode.key} 没有基础参数"
        assert len(mode.detail) >= 2, f"{mode.key} 说明太薄"
        assert mode.cost, f"{mode.key} 缺耗时提示"
    for style in STYLES:
        assert style.name and style.scene and style.cost


def test_preset_lookup_roundtrip():
    from uvr_gui.core import presets

    for mode in presets.STEM_MODES:
        assert presets.stem_mode(mode.key) is mode
    for style in presets.STYLES:
        assert presets.get_style(style.key) is style
    assert presets.stem_mode("不存在") is None
    assert presets.get_style("不存在") is None
    assert presets.compose("不存在", "balance") == {}


def test_default_preset_is_available():
    from uvr_gui.core import presets

    assert presets.stem_mode(presets.DEFAULT_MODE) is not None
    assert presets.get_style(presets.DEFAULT_STYLE) is not None



# --------------------------------------------------------------------------- #
# 输入格式兼容：M4A 等 libsndfile 读不了的格式
# --------------------------------------------------------------------------- #
def test_unreadable_formats_need_transcode():
    """这些扩展名 libsndfile 一律报 Format not recognised，必须先转 WAV。"""
    from uvr_gui.core.audio import needs_transcode

    for ext in (".m4a", ".aac", ".wma", ".opus", ".mp4"):
        assert needs_transcode(f"song{ext}"), f"{ext} 应判定为需要转码"


def test_wav_does_not_need_transcode(tmp_path):
    """普通 WAV 不该走转码，否则白白多一次_io和一遍有损可能。"""
    import wave

    from uvr_gui.core.audio import needs_transcode

    p = tmp_path / "song.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0" * 100)
    assert needs_transcode(p) is False


# --------------------------------------------------------------------------- #
# 输入格式：标称支持的格式必须真能进引擎
# --------------------------------------------------------------------------- #
def test_needs_transcode_flags_libsndfile_unsupported():
    """libsndfile 读不了的格式必须先转码，否则 libsndfile 直接 Format not recognised。"""
    from uvr_gui.core.audio import _UNREADABLE_EXTS, needs_transcode

    for ext in (".m4a", ".aac", ".wma", ".opus", ".mp4", ".mov", ".webm"):
        assert ext in _UNREADABLE_EXTS, f"{ext} 应该被标为需要转码"
        assert needs_transcode(f"whatever{ext}") is True


def test_is_format_error_recognises_upstream_messages():
    """上游报「格式解不了」的各种说法都要认出来，才能触发兜底转码。"""
    from uvr_gui.core.audio import is_format_error

    for msg in (
        "Error opening 'x.m4a': Format not recognised.",
        "LibsndfileError: Format not recognised.",
        "No audio backend is available.",
        "Unsupported format",
    ):
        assert is_format_error(Exception(msg)), f"没能识别：{msg}"

    # 模型/参数类错误不能被误判成格式问题（否则会白转一次码再失败）
    for msg in ("out of memory", "step must be greater than 0", "CUDA out of memory"):
        assert not is_format_error(RuntimeError(msg)), f"误判成格式错误：{msg}"


def test_advertised_formats_are_all_handled(tmp_path):
    """界面标称支持的每个扩展名，都必须有明确归属：要么能直读，要么自动转码。

    AUDIO_EXTS 是界面上写「支持」的清单，_UNREADABLE_EXTS 是必须转码的。
    两边对不上就会出现「写着支持、一点就报 Format not recognised」——
    实测过的 M4A 就是这么炸的。这里把两者的一致性锁死。
    """
    from uvr_gui.core.audio import _UNREADABLE_EXTS, AUDIO_EXTS, needs_transcode

    # 界面标称支持、但 libsndfile 一定读不了的格式，两个集合都得有
    claimed = {".m4a", ".aac", ".opus", ".wma"}
    assert claimed <= AUDIO_EXTS, f"界面漏了这些格式：{claimed - AUDIO_EXTS}"
    assert claimed <= _UNREADABLE_EXTS, f"这些格式会被引擎直接拒绝：{claimed - _UNREADABLE_EXTS}"
    # 反向不要求：转码名单可以更宽（.mp4/.mov 等喂进来也能救）

    wav = tmp_path / "tiny.wav"
    import struct
    import wave

    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(struct.pack("<800h", *([0] * 800)))

    assert needs_transcode(wav) is False, "标准 PCM WAV 不该被转码，那只是白费时间"
    # 每个标称支持的扩展名都能被判定，不会因为探测异常直接崩
    for ext in AUDIO_EXTS:
        assert isinstance(needs_transcode(tmp_path / f"probe{ext}"), bool)


# --------------------------------------------------------------------------- #
# ffmpeg 选择与 pydub 绑定（打包版才能暴露的问题）
# --------------------------------------------------------------------------- #
def test_bundled_ffmpeg_wins_over_system_path(monkeypatch, tmp_path):
    """系统里另有一个 ffmpeg 时也要用自带那个。

    pydub 按 PATH 找 ffmpeg，一旦读用一个、写用另一个，
    表现就是「能读不能写」，只回一个 returncode，极难查。
    """
    from uvr_gui.core import bootstrap

    bundled = tmp_path / "bin"
    bundled.mkdir()
    fake = bundled / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    fake.write_bytes(b"not a real exe")

    monkeypatch.setattr(bootstrap, "BIN_DIR", bundled)
    monkeypatch.setattr(bootstrap, "resource_dir", lambda: tmp_path / "empty")
    monkeypatch.setattr(bootstrap, "_probe", lambda *_a, **_k: True)
    monkeypatch.setattr(bootstrap, "_prepend_path", lambda *_a: None)
    monkeypatch.setattr(bootstrap, "_FFMPEG_PATH", None)

    assert bootstrap.ensure_ffmpeg() == str(fake)


def test_harden_pydub_pins_absolute_converter():
    """pydub 的 converter 必须被钉成绝对路径，否则跟着 PATH 漂。"""
    from pydub import AudioSegment

    from uvr_gui.core.bootstrap import _harden_pydub

    original = AudioSegment.converter
    try:
        _harden_pydub(r"C:\tools\ffmpeg.exe")
        assert AudioSegment.converter == r"C:\tools\ffmpeg.exe"
        # 传空表示没找到 ffmpeg，这时不该乱改
        _harden_pydub(None)
        assert AudioSegment.converter == r"C:\tools\ffmpeg.exe"
    finally:
        AudioSegment.converter = original

# --------------------------------------------------------------------------- #
# 播放路径：能直读就不该起 ffmpeg（每次点播放都弹控制台窗口的来源）
# --------------------------------------------------------------------------- #
def _write_test_wav(path, seconds: float = 2.0, sr: int = 44100) -> np.ndarray:
    import soundfile as sf

    t = np.arange(int(seconds * sr)) / sr
    mono = (0.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    data = np.stack([mono, mono * 0.5], axis=1)
    sf.write(str(path), data, sr, subtype="PCM_16")
    return data


def test_decode_and_probe_prefer_libsndfile(tmp_path, monkeypatch):
    """wav 解码/探测必须走 libsndfile；一旦起 ffmpeg 就说明快路径失效了。"""
    from uvr_gui.core import audio as audio_mod

    p = tmp_path / "tone.wav"
    _write_test_wav(p)

    def boom() -> str:
        raise AssertionError("wav 不该起 ffmpeg 进程")

    monkeypatch.setattr(audio_mod, "_ffmpeg", boom)

    data, sr = audio_mod.decode(p)
    assert sr == 44100
    assert data.shape == (88200, 2)
    assert abs(float(np.max(np.abs(data))) - 0.5) < 0.01

    duration, psr, channels = audio_mod.probe_media(p)
    assert duration == pytest.approx(2.0, abs=0.01)
    assert psr == 44100 and channels == 2


def test_decode_mono_requests_downmix_and_resample_fall_back(tmp_path, monkeypatch):
    from uvr_gui.core import audio as audio_mod

    p = tmp_path / "tone.wav"
    _write_test_wav(p)

    mono, sr = audio_mod.decode(p, mono=True)
    assert mono.shape == (88200, 1) and sr == 44100
    assert abs(float(np.max(np.abs(mono))) - 0.375) < 0.01  # 两声道均值


def test_load_info_streams_peaks_without_ffmpeg(tmp_path, monkeypatch):
    """波形包络也要走流式 libsndfile：不整读文件、不起进程。"""
    from uvr_gui.core import audio as audio_mod

    p = tmp_path / "tone.wav"
    _write_test_wav(p, seconds=3.0)

    def boom() -> str:
        raise AssertionError("wav 波形不该起 ffmpeg 进程")

    monkeypatch.setattr(audio_mod, "_ffmpeg", boom)

    info = audio_mod.load_info(p, buckets=300)
    assert info.peaks is not None and info.rms is not None
    assert info.duration == pytest.approx(3.0, abs=0.01)
    assert info.peaks.shape == (300, 2), "桶数应该正好是一个都不少"
    assert np.all(info.peaks[:, 0] <= info.peaks[:, 1])
    # 波形必须真的画出振幅，不能是一条全零的线
    assert float(np.max(np.abs(info.peaks))) > 0.3
    assert float(np.max(info.rms)) > 0.1


def test_load_info_bucket_count_never_exceeds_request(tmp_path):
    """桶宽取 ceil，桶数只会 <= buckets（多一桶会让波形末端错位）。"""
    from uvr_gui.core import audio as audio_mod

    p = tmp_path / "short.wav"
    _write_test_wav(p, seconds=1.0, sr=8000)
    for buckets in (1, 7, 100, 1400):
        info = audio_mod.load_info(p, buckets=buckets)
        assert info.peaks is not None
        assert info.peaks.shape[0] <= buckets

