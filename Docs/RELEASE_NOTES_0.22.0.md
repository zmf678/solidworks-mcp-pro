## SolidWorks MCP Pro v0.22.0

新增 20 个工具，共 108 个。原 88 个调用的参数顺序及默认值保持兼容。

- 装配支持批量放置、初始旋转、失败清理和进度查询。
- 新增齿轮配合、组件锁定和角度驱动。运动检查分别验证干涉、转向、角度比和复位。
- 支持配置、爆炸视图、多轮廓加工、斜齿轮、两种示意轴承和简化标准件。
- 提供装配工程图、BOM、自定义属性，以及可共用一次几何采集的 JSON、离线 HTML 和 MP4 导出。

**验证范围**为离线单元测试、COM 模拟及合成几何渲染。本版本未进行 SolidWorks 实机测试，原生调用和工程图布局仍待现场验证。齿形与轴承内构为近似，动画使用指定转角。

### Installation

Use the attached wheel in a dedicated environment or sync the tagged checkout. The distribution is now `solidworks-mcp-pro`. It retains the `solidworks_mcp` import path. Do not mix it with the upstream distribution in one environment.

```powershell
uv sync --frozen --extra video
uv run --no-sync solidworks-mcp-pro --info
```

The video extra adds MP4 export and requires an OpenGL 3.3 context. This release has offline test coverage only. Native SOLIDWORKS operations await live validation.

[Setup and examples](https://github.com/zmf678/solidworks-mcp-pro/blob/v0.22.0/Docs/PRO-0.22.md) · [Changelog](https://github.com/zmf678/solidworks-mcp-pro/blob/v0.22.0/CHANGELOG.md)
