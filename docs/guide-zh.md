# FoundryRuleCompiler 合成示例版

[英文首页](../README.md) · [实现与输入格式](implementation.md)

本工具从手册页保留来源证据，把人工核对过的规则字段编译为几何检查程序，再对 GDSII 或 OASIS 版图逐项测量。模型可以提出解释，规则含义需要使用者确认。公开版使用专门设计的教学层号、尺寸和电路，所有例子都可离线运行。

## 首次运行

建议在仓库根目录使用 Python 3.12。安装依赖需要联网。下列命令适用于 macOS 和 Linux，Windows PowerShell 可用 `.\.venv\Scripts\Activate.ps1` 激活环境。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-py312.txt '.[test]'
python -m pytest -q
python -m examples.spacing --out runs/spacing
frc-core demo --out runs/voids
frc-core selftest --out runs/selftest
```

每次使用新的输出目录。间距示例中，只有平行投影长度达到 200 nm 才要求间距至少为 120 nm。两种格式的四个样例都应依次得到 0、1、0、0 项发现。打开 `runs/spacing/gds-119-200/report.html` 查看唯一触发且间距不足的案例，具体边对和测量值见同目录的 `result.json`。

空区示例将含两个孔的子单元平移后放入顶层。每个孔的面积均为 100,000 nm²，单独比较时都低于 200,000 nm²。打开 `runs/voids/findings/report.html` 查看两项发现。独立整数网格算法会复核每个孔的面积、位置与判定。

## 从几何到端子

```bash
python -m examples.inverter --out runs/inverter
python -m examples.inverter --disconnect --out runs/open-tap
```

第一个例子中两只器件的四端网络以及几何参数均匹配。第二个例子保留文字标签，仅断开衬底接触，预期报告 NMOS 体端不匹配和孤立接触，退出码为 1。教学适配器仅针对公开例子的材料和器件定义。

## 换用自己的输入

复制 `examples/submission.template.json` 和 `examples/rules.synthetic.json` 到独立工作目录，填入版图路径、真实根单元、层号及数据类型。用已核对的规则替换合成条目。几何输入要求 1 nm 整数网格，基础编译支持宽度、间距、材料面积、逐孔面积和禁止相交。其他检查需要显式程序，构造方式见 `tests/test_geometry_profiles.py`。

```bash
frc-core capabilities
frc-core check --submission path/to/submission.json --out runs/custom
```

检查动作返回 0 表示所选检查未报告发现，1 表示有候选发现，2 表示阻塞、错误或输入拒绝。演示和自检只要符合预期就返回 0。没有候选发现时，仍需核对测量对象、触发条件与覆盖范围。

离线回放使用手写响应，无法衡量真实模型的识别率。外部模型调用需通过单独的 `read-pages` 命令明确开启。仅发送有权传输的内容。结果可能含本地路径、引用和版图坐标，请保存在仓库之外。本工具不提供整套工艺验证或生产签核。
