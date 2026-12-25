# Classic-Adobe-DCP-for-LrC

Builds pre-2018 style `Adobe Standard` and `Adobe Color` profiles for any camera supported by Adobe Lightroom Classic / Camera Raw. The script reads locally installed Adobe profiles to compile locally—no ColorChecker shoot required, and the target camera's native `As Shot` White Balance readings stay unchanged.

> **Test Case Note**: While this tool supports all cameras installed in ACR/LrC, **all visual comparisons and 24-patch ColorChecker measurements in this README were tested using `Canon EOS R6 Mark II` and `Canon EOS 5D Mark III` profiles.**
>
> Unofficial personal project, not affiliated with Canon, Adobe, or any camera manufacturer. This repository contains only source code and comparison crops—no Adobe `.dcp`/`.xmp` profiles or RAW files are included.

[中文说明见下方](#classic-adobe-dcp-for-lrc-中文说明)

## Background: What Changed in Adobe's Profiles

Photographers moving from **pre-2018 cameras** (e.g., Canon EOS 5D Mark II / 5D Mark III / 6D, Nikon D800, Sony SLT-A99V) to newer bodies often notice that default Adobe renders look noticeably paler, with blue skies shifting toward purple. Beyond sensor differences, this comes directly from how Adobe changed its `Adobe Standard` base profiles—combined with the post-**2018** shift (ACR 10.3 / Lightroom Classic 7.3) to `Adobe Color` stacked on top of those newer bases.

Across 1,337 locally installed official `Adobe Standard.dcp` profiles, 438 older bodies use a `ForwardMatrix` with negative off-diagonal terms, while 899 newer bodies switched to strictly non-negative matrices. Comparing two Canon bodies as an example (`ForwardMatrix2` expressed in ProPhoto RGB, plus `HueSatMap` and `LookTable` saturation multipliers):

| Camera | `PP_FM2` range (ProPhoto) | `HueSatMap` sat median / max | `LookTable` sat min |
| --- | :---: | :---: | :---: |
| EOS 5D Mark III (pre-2018 style) | `-0.3194 ~ +1.3354` | `1.005× / 1.121×` | `0.879×` |
| EOS R6 Mark II (newer style) | `+0.0002 ~ +0.8635` | `1.459× / 1.911×` | `0.782×` |

- **Pre-2018 profiles**: `ForwardMatrix` contains negative off-diagonal terms, preserving chroma in the matrix step. `HueSatMap` barely alters saturation (`~1.00×`), and `LookTable` compression is gentle (`0.879×`), yielding richer colors and cleaner blue skies.
- **Newer profiles (and post-2018 `Adobe Color` on top)**: To avoid clipping extreme lighting, Adobe switched to a **strictly non-negative `ForwardMatrix`** that pulls primaries inward, then boosts chroma back in `HueSatMap` (up to `1.91×`) with heavier `LookTable` rolloff (down to `0.782×`). The visible result is **lower overall saturation** (~11%–15% lower median chroma on ColorChecker in the R6 Mark II vs. 5D Mark III test case) and a **purplish cast in blue skies**.

This project maps newer cameras back to the pre-2018 style Adobe pipeline for richer colors and cleaner blue skies.

## Real-World Comparison (Test Case: R6 Mark II → 5D Mark III)

Both pairs were shot by the author on a **Canon EOS R6 Mark II** and exported from Lightroom Classic in sRGB with identical exposure and white balance—only the profile changes (Left: default **`Adobe Color`**; Right: **`Classic Adobe Color`** built with `Canon EOS 5D Mark III` as reference in `bridge` mode).

![Sky and sea comparison](assets/compare_sky_sea.jpg)

- **Sky and sea**: Default `Adobe Color` pushes the sky toward purple (`a* = +0.5`, hue `H = 270.8°`). With the classic profile, the sky shifts back to a cleaner blue (`a* = -5.1`, `H = 262.6°`) and sea chroma increases from `C* = 29.1` to `31.3`.

![Sunrise wall comparison](assets/compare_sunrise_wall.jpg)

- **Sunrise stonework and morning sky**: The sky shifts from purplish to deeper blue (`H: 267.6° → 263.5°`, `C*: 38.9 → 41.9`), while sunlit stone and foliage recover richer warm tones (stone `C*: 47.2 → 54.6`).

## Trade-off Under High-Saturation Artificial Lighting

Adobe moved away from negative off-diagonal `ForwardMatrix` entries for a real reason. Because this profile restores that pre-2018 matrix style, it shares the same limitation:

- Under **extreme narrow-band or high-saturation artificial lights** (stage/concert LEDs, saturated blue/red/magenta neon, pure-color LED wash lights), a `ForwardMatrix` with negative off-diagonal terms can drive a ProPhoto RGB channel **below zero (`< 0`)** and hard-clip before `HueSatMap` and `LookTable` run.
- That can cause harsh transitions, flat clipped color patches, or abrupt hue shifts on saturated light sources.
- For daylight, twilight, and normal lighting, this profile gives richer color and cleaner skies; for extreme LED/stage lighting, switch back to your camera's native `Adobe Color`.

## How It Works (Two Modes)

By default, `Canon EOS 5D Mark III` serves as the pre-2018 reference body (override with `--ref-camera`). The target camera's own `ColorMatrix1/2` are preserved so `As Shot` Temp/Tint readings do not drift, Tags `50932` and `51109` (`BaselineExposureOffset`) are omitted, and the output uses Adobe's two-layer structure (`.dcp` base + enhanced `.xmp` with `Adobe Color`'s `LookTable` and `ToneCurvePV2012`).

`--mode auto` chooses between:

1. **`bridge` mode (same-brand precision bridge)**: Selected when target and reference share the same brand, compatible `Camera Neutral` / `Camera Faithful` profiles (`PP_FM ≈ I`), and the solved Jacobian matrix passes sanity bounds (`0.80 <= diag(M) <= 1.15`, `max(|off_diag|) <= 0.25`). Computes `FM_1/2 = FM_ref @ M_sensor`. **Verified end-to-end on Canon EOS R6 Mark II → 5D Mark III.**
2. **`cm2fm` mode (universal fallback)**: Used for all other cameras without compatible shared styles (e.g., `Sony ILCE-7M4`, `Nikon Z 8`, `Fujifilm X-T5`, `Leica Q3`). Reconstructs negative-off-diagonal `ForwardMatrix1/2` directly from the target camera's `ColorMatrix1/2` and pairs them with the reference camera's classic `HueSatMap` and `LookTable`.

## Usage

Requires Python >= 3.10, `numpy`, and a local installation of Adobe Lightroom Classic, Camera Raw, or the free [Adobe DNG Converter](https://helpx.adobe.com/camera-raw/using/adobe-dng-converter.html).

```bash
git clone https://github.com/SntDan/Classic-Adobe-DCP-for-LrC.git
cd Classic-Adobe-DCP-for-LrC
pip install numpy

# List locally installed camera models (tagged legacy-FM / new-FM)
python build_classic_dcp.py --list-cameras --search "R6"

# Tested reference case: Canon EOS R6 Mark II (auto bridge -> Canon EOS 5D Mark III)
python build_classic_dcp.py --camera "Canon EOS R6 Mark II" --install

# Other brands (auto cm2fm universal mode)
python build_classic_dcp.py --camera "Sony ILCE-7M4" --install
python build_classic_dcp.py --camera "Nikon Z 8" --install
python build_classic_dcp.py --camera "Fujifilm X-T5" --install

# Custom prefix / reference body / Adobe CameraRaw directory
python build_classic_dcp.py --camera "Nikon Z 8" --ref-camera "Nikon D800" --prefix "Classic Nikon" --adobe-dir "/path/to/CameraRaw" --install
```

Restart Lightroom Classic after installing and look under **Develop → Profile → Browse**:

- `Classic Adobe Standard` (base `.dcp`)
- `Classic Adobe` group → `Classic Adobe Color` (two-layer enhanced `.xmp`)

## ColorChecker Verification (Test Case: Canon EOS R6 Mark II vs. 5D Mark III)

All measurements below come from the **`Canon EOS R6 Mark II` + `Canon EOS 5D Mark III`** test case (mean 24-patch `CIEDE2000` and median chroma ratio in sRGB, `As Shot` WB, `0.00 EV`):

| Test Scene | Adobe Standard Mean `ΔE₀₀` (Chroma) | Adobe Color Mean `ΔE₀₀` (Chroma) |
| --- | :---: | :---: |
| Same-lens ColorChecker `03-10` (24-70) | `2.47 → 0.92` (`0.88 → 0.99`) | `2.29 → 0.76` (`0.89 → 1.00`) |
| Same-lens ColorChecker `07-05` (24-70) | `2.88 → 1.30` (`0.84 → 0.97`) | `2.65 → 1.39` (`0.85 → 0.97`) |
| Same-lens ColorChecker `07-11` (24-70) | `2.88 → 1.19` (`0.85 → 0.99`) | `2.81 → 1.18` (`0.86 → 1.00`) |
| Imaging Resource Still Life ISO 100 | `2.41 → 1.54` (`0.89 → 0.98`) | `2.36 → 1.63` (`0.89 → 0.98`) |

*Note: Other brands in `cm2fm` mode have passed build and matrix sanity audits but have not been benchmarked on real ColorChecker shots (for reference, R6 II `03-10` under `cm2fm` ablation improved from `2.47` to `2.05 ΔE₀₀`, fixing much of the purple sky cast and yellow/cyan shift, though matching red/green chroma less closely than `bridge` mode). Dual-illuminant interpolation cannot fully capture discontinuous spectra such as fluorescent lamps or narrow-band LEDs.*

## License & Sample Attribution

- **Source code**: **[MIT License](LICENSE)**.
- **Comparison images** (`assets/compare_sky_sea.jpg`, `assets/compare_sunrise_wall.jpg`): photographed and copyrighted by the author (`© SntDan`).

---

# Classic-Adobe-DCP-for-LrC（中文说明）

为任意已被 Adobe Lightroom Classic / Camera Raw 收录的相机生成 **2018 年前旧版风格**的 `Adobe Standard` 与 `Adobe Color` 配置文件。脚本仅读取本机已安装的官方 Adobe 配置文件在本地编译，不需要拍摄色卡，也不改变目标相机原有的 `As Shot` 白平衡读数。

> **测试案例说明**：本工具支持所有已安装的 ACR 相机型号，但本 README 中展示的**实拍对比图与 24 色卡实测数据均使用 `Canon EOS R6 Mark II` 与 `Canon EOS 5D Mark III` 配置文件作为测试案例完成**。
>
> 非官方个人项目，与 Canon、Adobe 或任何相机厂商无关联。仓库只包含源代码与局部对比图，不包含任何 Adobe `.dcp` / `.xmp` 文件或 RAW 样片。

## 背景：Adobe 配置文件的变化

用过 **2018 年前的相机**（如 Canon EOS 5D Mark II / 5D Mark III / 6D、Nikon D800、Sony SLT-A99V 等）再换到新款机身的人，通常会在 Lightroom 里觉得默认色彩变淡了，尤其是蓝天容易偏紫、画面整体发灰。这不只是传感器差异，更直接的原因是 Adobe 改变了机身 `Adobe Standard` 配置文件的构建方式，再加上 2018 年（ACR 10.3 / Lightroom Classic 7.3）起默认切换到了基于新基底的 `Adobe Color`。

在本机已安装的 1,337 个官方 `Adobe Standard.dcp` 中，438 个旧机型使用带负项 `ForwardMatrix`，899 个新机型改为严格非负 `ForwardMatrix`。以两台佳能机身作为对比示例：

| 机身 | `PP_FM2` 范围（ProPhoto） | `HueSatMap` 饱和度中位数 / 最大值 | `LookTable` 饱和度最小值 |
| --- | :---: | :---: | :---: |
| EOS 5D Mark III（2018 年前旧风格） | `-0.3194 ~ +1.3354` | `1.005× / 1.121×` | `0.879×` |
| EOS R6 Mark II（新风格） | `+0.0002 ~ +0.8635` | `1.459× / 1.911×` | `0.782×` |

- **2018 年前的旧配置文件**：`ForwardMatrix` 带有负的非对角项，色度直接在矩阵阶段拉开，`HueSatMap` 几乎不动（约 `1.00×`），`LookTable` 的饱和度压缩也较轻（`0.879×`），直出色彩更浓郁，蓝天更正。
- **新款配置文件（含 2018 年后的 `Adobe Color` 组合）**：Adobe 为了防止极端光色溢出，将 `ForwardMatrix` 改成**严格非负**，先大幅往内压缩三原色，再靠 `HueSatMap`（最高拉到 `1.91×`）把颜色拉回去，同时 `LookTable` 在高饱和区域的压制更强（最低 `0.782×`）。实际观感就是**整体饱和度偏低**（R6 Mark II 对比 5D Mark III 色卡实测色度中位数低约 11%–15%），**蓝天明显偏紫**。

这个项目的目标很直接：把现代相机映射回 2018 年前的旧式 Adobe 管线，恢复更浓郁的色彩和更干净的蓝色天空。

## 实拍局部左右对比（测试案例：R6 Mark II → 5D Mark III）

以下两组照片均由作者本人使用 **Canon EOS R6 Mark II** 拍摄，在 Lightroom Classic 中使用**完全相同的曝光和白平衡**导出（sRGB），唯一改动是切换配置文件：左侧为 R6 Mark II 默认 **`Adobe Color`**，右侧为本项目使用 `Canon EOS 5D Mark III` 参考配置生成的 **`Classic Adobe Color`**（`bridge` 模式）。

![海面与天空对比](assets/compare_sky_sea.jpg)

- **海面与天空**：默认 `Adobe Color` 下天空发灰偏紫（采样区域 `a* = +0.5`, 色相 `H = 270.8°`）；切换后转为更干净的蓝色（`a* = -5.1`, `H = 262.6°`），海水色度也从 `C* = 29.1` 回到 `31.3`。

![日出石墙与天空对比](assets/compare_sunrise_wall.jpg)

- **日出石墙与清晨天空**：天空从偏紫变得更蓝更饱满（`H: 267.6° → 263.5°`, `C*: 38.9 → 41.9`），受光石墙与植物恢复了旧版 Adobe 常见的浓郁暖调（石墙 `C*: 47.2 → 54.6`）。

## 关于高饱和灯光的重要说明

Adobe 当年放弃带负数的 `ForwardMatrix` 并非偶然。由于本项目还原了 2018 年前的带负项 `ForwardMatrix`，它也会同时继承这一机制在极端人工光源下的缺点：

- 在**高饱和、窄光谱人工灯光**下（例如演唱会/舞台 LED 灯、纯蓝/纯红/洋红霓虹灯、某些廉价彩光灯），带负非对角项的 `ForwardMatrix` 更容易把某个 ProPhoto RGB 通道算成**负数（`< 0`）**，在进入 `HueSatMap` / `LookTable` 之前就发生硬裁切。
- 表现上可能出现：高饱和灯具边缘过渡生硬、局部色块发平/丢失层次，或色相突然偏移。
- 日常日光、阴天、暮色、常规室内光下这套配置效果更自然浓郁；遇到极端彩光舞台或霓虹场景时，建议直接切回目标相机原生 `Adobe Color`。

## 通用原理与两种模式

编译器默认以 `Canon EOS 5D Mark III` 作为 2018 年前风格的参考机身（可通过 `--ref-camera` 切换），保留目标相机自身的 `ColorMatrix1/2`（`As Shot` 色温/色调读数不变），省略 Tag `50932` 与正 `BaselineExposureOffset`（Tag `51109`），并按双层结构输出底层 `.dcp` + 外层增强 `.xmp`（叠加 `Adobe Color` 的 `LookTable` 与 `ToneCurvePV2012`）。

`--mode auto` 会自动选择以下两种映射方式：

1. **`bridge` 模式（同品牌高精度桥接）**：当目标机与参考机同品牌、共享 `Camera Neutral` / `Camera Faithful`（`PP_FM ≈ I`）且雅可比矩阵通过合理性检查（`0.80 <= diag(M) <= 1.15`）时启用。通过中性灰邻域 `ProfileLookTable` 雅可比矩阵求得 `M_sensor`，计算 `FM_1/2 = FM_ref @ M_sensor`。**佳能 R6 Mark II → 5D Mark III 已完整实测验证。**
2. **`cm2fm` 模式（全品牌通用回退）**：当无共享风格或跨代原厂风格缩放不一致时（如索尼 `A7 IV`、尼康 `Z 8`、富士 `X-T5`、徕卡 `Q3` 等），直接从目标相机自身的 `ColorMatrix1/2` 还原带负项的 `ForwardMatrix1/2`，再叠加老式参考机的 `HueSatMap` 与 `LookTable`。覆盖所有 ACR 收录机型。

## 使用方法

需要 Python >= 3.10、`numpy`，以及本机已安装的 Adobe Lightroom Classic、Camera Raw 或免费的 [Adobe DNG Converter](https://helpx.adobe.com/camera-raw/using/adobe-dng-converter.html)。

```bash
git clone https://github.com/SntDan/Classic-Adobe-DCP-for-LrC.git
cd Classic-Adobe-DCP-for-LrC
pip install numpy

# 列出本机可用的相机型号（标注 legacy-FM / new-FM）
python build_classic_dcp.py --list-cameras --search "R6"

# 本案例测试组合：Canon EOS R6 Mark II（自动启用 bridge -> Canon EOS 5D Mark III）
python build_classic_dcp.py --camera "Canon EOS R6 Mark II" --install

# 其他任意品牌示例（自动启用 cm2fm 通用模式）
python build_classic_dcp.py --camera "Sony ILCE-7M4" --install
python build_classic_dcp.py --camera "Nikon Z 8" --install
python build_classic_dcp.py --camera "Fujifilm X-T5" --install

# 自定义名称前缀 / 参考老机型 / Adobe 配置文件根目录
python build_classic_dcp.py --camera "Nikon Z 8" --ref-camera "Nikon D800" --prefix "Classic Nikon" --adobe-dir "/path/to/CameraRaw" --install
```

安装后重启 Lightroom Classic，在「修改照片 → 配置文件 → 浏览」中即可看到：

- `Classic Adobe Standard`（底层 `.dcp`）
- `Classic Adobe` 分组 → `Classic Adobe Color`（两层 `.xmp` 增强配置）

## 色卡实测（测试案例：Canon EOS R6 Mark II vs. 5D Mark III）

以下实测数据全部基于 **`Canon EOS R6 Mark II` 与 `Canon EOS 5D Mark III` 配置文件**，在统一 sRGB、原照白平衡、0.00 EV 下测得 24 色卡平均 `CIEDE2000` 色差与色度比中位数：

| 测试场景 | Adobe Standard 平均 `ΔE₀₀`（色度比） | Adobe Color 平均 `ΔE₀₀`（色度比） |
| --- | :---: | :---: |
| 同镜头色卡 `03-10`（24-70） | `2.47 → 0.92`（`0.88 → 0.99`） | `2.29 → 0.76`（`0.89 → 1.00`） |
| 同镜头色卡 `07-05`（24-70） | `2.88 → 1.30`（`0.84 → 0.97`） | `2.65 → 1.39`（`0.85 → 0.97`） |
| 同镜头色卡 `07-11`（24-70） | `2.88 → 1.19`（`0.85 → 0.99`） | `2.81 → 1.18`（`0.86 → 1.00`） |
| Imaging Resource Still Life ISO 100 | `2.41 → 1.54`（`0.89 → 0.98`） | `2.36 → 1.63`（`0.89 → 0.98`） |

*注：其他品牌机型的 `cm2fm` 模式已完成编译与矩阵自检，尚未进行同场景实拍色卡测试（参考：R6 II `03-10` 的 `cm2fm` 消融测试为 `2.47 → 2.05 ΔE₀₀`，明显减轻天空偏紫与黄/青偏差，但红绿饱和度贴合度低于同品牌 `bridge` 模式）。受 DNG 双光源插值限制，荧光灯或窄带 LED 等非连续光谱下仍可能存在残余色偏。*

## 许可与样片版权

- **源代码**：基于 **[MIT License](LICENSE)** 发布。
- **对比样片**（`assets/compare_sky_sea.jpg`、`assets/compare_sunrise_wall.jpg`）：由作者本人拍摄并拥有版权（`© SntDan`）。
