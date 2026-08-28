# 构建产物

本目录在版本库里是空的——41 个产物合计约 270 MB（PyInstaller 的三类被试各 5–45 MB），不适合入库。

**证据链不依赖二进制入库。** 每个产物的 SHA-256、字节数、构建命令、工具链版本与符号需求都记录在 [`../raw/d2_builds.json`](../raw/d2_builds.json)；运行矩阵 [`../raw/d3_runmatrix.json`](../raw/d3_runmatrix.json) 的每一格还带有 `artifact_sha256` 字段，标明该格执行的究竟是哪一个二进制。

## 本地重建

```bash
python3 scripts/collect_d2_builds.py      # 重建全部 41 个产物到 artifacts/<base>/
python3 scripts/verify.py                 # 逐个复算 SHA-256 并与采集记录比对
```

`verify.py` 的「全部产物 SHA-256 与采集记录一致」这条断言在产物不存在时会跳过并给出提示，在产物存在时才真正校验。因此在一个刚 clone 的仓库里它不会误报失败，而在重建之后能立刻发现字节级差异。

需要注意：重建不保证字节级可复现（编译器嵌入的时间戳、路径、以及 pip 解析到的依赖版本都会变），因此 SHA-256 比对的用途是**确认矩阵结果对应的二进制没有被换掉**，而不是验证跨机器可复现构建。
