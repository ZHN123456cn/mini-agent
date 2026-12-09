"""weather：模拟天气查询（题目允许自拟工具）。"""

from __future__ import annotations

from .base import Tool, ToolSpec

_FAKE = {
    "北京": ("晴", 26, 40),
    "上海": ("多云", 24, 65),
    "广州": ("雷阵雨", 30, 82),
    "深圳": ("阵雨", 29, 78),
    "杭州": ("阴", 23, 70),
    "成都": ("小雨", 21, 85),
    "厦门": ("晴间多云", 28, 72),
}


class WeatherTool(Tool):
    spec = ToolSpec(
        name="weather",
        description="查询指定城市今天的天气（模拟数据）。",
        parameters={
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "城市名，如 北京、成都"},
            },
            "required": ["city"],
        },
    )

    def run(self, ctx, args) -> str:
        city = str(args["city"]).strip().rstrip("市")
        data = _FAKE.get(city)
        if data is None:
            return f"暂未收录 {city} 的天气数据。可查询：{'、'.join(_FAKE)}"
        sky, temp, humidity = data
        return f"{city}今天{sky}，气温 {temp}℃，湿度 {humidity}%。"
