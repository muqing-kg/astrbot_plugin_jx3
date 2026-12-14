import base64
import html
import re
from functools import lru_cache
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional
from zoneinfo import ZoneInfo

from astrbot.api import AstrBotConfig
import astrbot.api.message_components as Comp

from .plugin_log import logger
from .request import APIClient, network_error_message
from .sqlite import AsyncSQLiteDB
from .fun_basic import week_to_num,compare_date_str,format_time,format_duration,format_short_time
from .template import load_template
from .credentials import (
    CredentialRuntimeError,
    credential_failure,
    credential_message,
    current_token,
    current_ticket,
)
from .session_policy import camp_code, exception_notice
from .rank_catalog import RANK_NAME_INDEX

# 榜单分类 → 上游端点
_RANK_ENDPOINTS = {
    "个人排行": "/rank/records",
    "帮会排行": "/rank/guild",
    "绝境战场": "/rank/battle",
    "据点贡献": "/rank/castle",
}





# /calcd/attribute 的五彩石与词条用 at* 英文键，属性面板用中文名，这里统一成中文
_ATTRIBUTE_LABELS = {
    "atVitalityBase": "体质",
    "atSpunkBase": "元气",
    "atStrengthBase": "力道",
    "atAgilityBase": "身法",
    "atSpiritBase": "根骨",
    "atMagicAttackPowerBase": "内功攻击",
    "atPhysicsAttackPowerBase": "外功攻击",
    "atPoisonAttackPowerBase": "毒性内功攻击",
    "atAllTypeAttackPowerBase": "全攻击",
    "atMagicCriticalStrike": "内功会心",
    "atPhysicsCriticalStrike": "外功会心",
    "atPoisonCriticalStrike": "毒性内功会心",
    "atAllTypeCriticalStrike": "全会心",
    "atMagicCriticalDamagePowerBase": "内功会心效果",
    "atPhysicsCriticalDamagePowerBase": "外功会心效果",
    "atPoisonCriticalDamagePowerBase": "毒性内功会心效果",
    "atAllTypeCriticalDamagePowerBase": "全会心效果",
    "atMagicOvercomeBase": "内功破防",
    "atPhysicsOvercomeBase": "外功破防",
    "atPoisonOvercomeBase": "毒性内功破防",
    "atAllTypeOvercomeBase": "全破防",
    "atToughnessBase": "御劲",
    "atDecriticalDamagePowerBase": "化劲",
    "atHasteBase": "加速",
    "atStrainBase": "无双",
    "atSurplusValueBase": "破招",
    "atPVXAllRound": "全能",
    "atMaxHealthBase": "气血上限",
    "atMagicShieldBase": "内功防御",
    "atPhysicsShieldBase": "外功防御",
}

_SAND_CASTLE_NAMES = frozenset({
    "不空关", "大理山城", "啖杏林", "飞沙关", "枫湖寨", "凤鸣堡", "扶风郡",
    "红莲岗", "激流坞", "金门关", "惊虬谷", "澜沧城", "烈日岗", "凛风堡",
    "龙门镇", "盘龙坞", "千岩关", "青云坞", "秋雨堡", "日月崖", "神池岭",
    "世外坡", "霜戈堡", "卧龙坡", "武王城", "逐鹿坪",
})

# 接口事件总表里混入的非奇遇条目（游戏奇遇名单与官方图集都没有它们），查询时直接跳过
IGNORED_SERENDIPITY_EVENTS = frozenset({
    "茶馆悬赏", "英雄客",
})

# 装备详情的配装类型：PVP/PVE/PVX 是玩家习惯写法，服务端只认中文四值
_EQUIP_TYPE_ALIASES = {
    "pvp": "竞技对抗",
    "竞技对抗": "竞技对抗",
    "pve": "秘境挑战",
    "秘境挑战": "秘境挑战",
    "pvx": "休闲",
    "休闲": "休闲",
    "通用": "通用",
}


def _chunk(items: list, size: int) -> list:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _style_text(style: Optional[dict]) -> str:
    """把布局数字转成 px 内联样式，字符串值原样保留。"""
    parts = []
    for key in ("top", "right", "bottom", "left", "width", "height", "fontSize", "lineHeight", "transform"):
        value = (style or {}).get(key)
        if value is None or value == "":
            continue
        if isinstance(value, (int, float)):
            value = f"{value}px"
        parts.append(f"{key}:{value}")
    return ";".join(parts)





_RANK_FIELD_ALIASES = {
    "szName": "name",
    "szTongName": "tongName",
    "szCampName": "campName",
    "szForceName": "forceName",
    "szMasterName": "masterName",
    "szCastleName": "castleName",
    "szCorpsName": "corpsName",
    "nScore": "totalScore",
    "nLevel": "level",
    "byLevel": "level",
    "nRank": "rank",
    "nMemberCount": "memberCount",
    "nMaxMemberCount": "maxMemberCount",
    "nMaxLimit": "maxLimit",
    "nTitlePoint": "titlePoint",
    "nTotalPoint": "totalPoint",
    "nSupplyPoint": "supplyPoint",
    "nContribution": "contribution",
    "byForceID": "forceId",
    "nForceID": "forceId",
    "dwForceID": "forceId",
    "eCamp": "campId",
    "dwSeasonWinCount": "seasonWinCount",
    "dwSeasonLoseCount": "seasonLoseCount",
    "dwSeasonTotalCount": "seasonTotalCount",
    "nCorpsLevel": "corpsLevel",
}


def _alias_rank_item(item: dict) -> dict:
    """把榜单项里的缩写字段（szName/nScore…）补成模板沿用的旧名。"""
    for source, target in _RANK_FIELD_ALIASES.items():
        if item.get(target) in (None, "") and item.get(source) not in (None, ""):
            item[target] = item[source]
    return item


_TREE_SKIP_KEYS = frozenset({
    "icon", "iconurl", "icon_url", "image", "img", "url",
    "showavatar", "avatar", "color", "background", "uuid", "guid",
})

_TREE_LABELS = {
    "name": "名称", "title": "名称", "boss": "首领", "bossname": "首领",
    "dungeon": "副本", "dungeonname": "副本", "map": "地图", "mapname": "地图",
    "level": "层数", "levels": "层数", "count": "次数", "quality": "品质",
    "itemname": "物品", "items": "掉落", "drops": "掉落", "rewards": "奖励",
    "list": "列表", "data": "数据", "type": "类型", "mode": "模式",
    "difficulty": "难度", "time": "时间", "date": "日期",
    "server": "区服", "servername": "区服", "school": "门派",
    "forcename": "体型", "bodyname": "体型", "campname": "阵营",
    "tongname": "帮会", "rolename": "角色", "role": "角色",
    "money": "金币", "price": "价格", "score": "分数", "roll": "掷点",
    "index": "序号", "total": "总数", "note": "说明", "desc": "说明",
}


def _tree_scalar(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def _tree_lines(value: Any, depth: int = 0) -> list[str]:
    """把结构未知的接口数据按层级摊成文本行。"""
    pad = "  " * depth
    lines: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _TREE_SKIP_KEYS:
                continue
            if item in (None, "", [], {}):
                continue
            label = _TREE_LABELS.get(str(key).lower(), str(key))
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{label}：")
                lines.extend(_tree_lines(item, depth + 1))
            else:
                lines.append(f"{pad}{label}：{_tree_scalar(item)}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            if item in (None, "", [], {}):
                continue
            if isinstance(item, dict):
                if index and lines and lines[-1] != "":
                    lines.append("")
                lines.extend(_tree_lines(item, depth))
            elif isinstance(item, list):
                lines.extend(_tree_lines(item, depth))
            else:
                lines.append(f"{pad}· {_tree_scalar(item)}")
    elif value not in (None, ""):
        lines.append(f"{pad}{_tree_scalar(value)}")
    return lines


def _tree_rows(data: Any, limit: int = 200) -> tuple[list[list[str]], bool]:
    """把层级文本转成两列表格行，缩进用全角空格保留。"""
    rows: list[list[str]] = []
    for line in _tree_lines(data):
        stripped = line.lstrip(" ")
        if not stripped:
            if rows and rows[-1][0]:
                rows.append(["", ""])
            continue
        indent = "　" * ((len(line) - len(stripped)) // 2)
        label, sep, value = stripped.partition("：")
        rows.append([indent + label, value if sep else ""])
    # shortcut: 接口字段未公开，先按 200 行截断；官方补文档后换成专用模板
    return rows[:limit], len(rows) > limit


class JX3APIService:
    def __init__(self, config: AstrBotConfig, sqlite: AsyncSQLiteDB, cache_sqlite: Optional[AsyncSQLiteDB] = None):
        # 实例化 API Client
        self._api: APIClient = APIClient(
            ssl_verify=bool(config.get("jx3api_ssl_verify", True)),
            proxy=str(config.get("proxy", "") or ""),
        )
        # 引用插件配置文件
        self._config = config
        # 引用sqlite
        self._sql_db = sqlite
        self._cache_db = cache_sqlite or sqlite

        self.command_catalog: dict | None = None
        self.push_names: dict[str, str] = {}
        # 最近一次请求层面的失败提醒（超时、连接失败等），由 _base_request 写入
        self._last_transport_error = ""
        

    @property
    def token(self) -> str:
        return current_token(str(self._config.get("jx3api_token", "") or ""))

    @property
    def ticket(self) -> str:
        return current_ticket(str(self._config.get("jx3api_ticket", "") or ""))

    @property
    def base_url(self) -> str:
        return str(self._config.get("jx3api_base_url") or "https://www.jx3api.com").rstrip("/")

    async def close(self):
        """释放底层 APIClient 资源"""
        if self._api:
            await self._api.close()

    async def check_credential_pool_status(self, sessions) -> None:
        """在数据库就绪后检查 SQLite 全局凭据池，替代启动时对旧配置键的误判。"""
        has_token = bool(await sessions.list_active_global_credentials("token"))
        has_ticket = bool(await sessions.list_active_global_credentials("ticket"))
        if not has_token:
            logger.warning("全局接口令牌池为空，未配置群属接口令牌的会话将无法使用付费查询")
        if not has_ticket:
            logger.warning("全局推栏标识池为空，需要推栏的功能将依赖全局凭据池或群属凭据池")


    def _init_return_data(self) -> Dict[str, Any]:
            """初始化标准的返回数据结构"""
            return {
                "code": 0,
                "msg": "功能函数未执行",
                "data": {},
                "temp": "",
                "icons": {}
            }

    
    async def _base_request(
        self, 
        api_path: str, 
        params: Optional[Dict[str, Any]] = None, 
        out: Optional[str] = "data"
    ) -> Optional[Any]:
        """
        基础请求封装，处理配置获取和API调用。
        """
        self._last_transport_error = ""
        try:
            if not self._api:
                logger.error("API client is not initialized")
                self._last_transport_error = "网络请求失败，请稍后再试"
                return None

            api_url = self.base_url + api_path
            data = await self._api.get(api_url, params=params, out_key=out)
            
            if not data:
                logger.warning(f"获取接口信息失败或返回空数据: {api_url}")
                self._last_transport_error = str(
                    getattr(self._api, "last_error", "") or "网络请求失败，请稍后再试"
                )
            
            return data
            
        except Exception as e:
            logger.error(f"基础请求调用出错 ({api_path}): {e}")
            self._last_transport_error = network_error_message(e)
            return None


    async def _request_api(
        self,
        path: str,
        params: Dict[str, Any],
        processor: Optional[
            Callable[[Any, Dict[str, Any]], Any | Awaitable[Any]]
        ] = None,
        template: Optional[str] = None,
    ) -> Dict[str, Any]:
        """通用接口请求与模板处理。"""
        return_data = self._init_return_data()

        data = await self._base_request(path, params)
        if isinstance(data, dict) and data.get("_error"):
            credential_result = credential_failure(
                data.get("_error"), data.get("_code")
            )
            credential_kind, credential_raw = credential_result or ("", "")
            if not credential_kind and data.get("_code") == 401:
                credential_kind = "token"
                credential_raw = data.get("_error")
            if credential_kind:
                raise CredentialRuntimeError(
                    credential_kind,
                    credential_message(credential_kind, credential_raw),
                )
            if data.get("_code") == 400 and "参数" in str(data.get("_error") or ""):
                raise ValueError("缺少参数")
            return_data["msg"] = self._token_error_message(data.get("_error"))
            return return_data
        if data is None:
            return_data["msg"] = self._last_transport_error or "网络请求失败，请稍后再试"
            return return_data

        try:
            await processor(data, return_data)
        except Exception as e:
            logger.exception(f"数据处理时出错: {e}")
            return_data["msg"] = exception_notice(e)
            return return_data

        if return_data.get("msg") and return_data.get("msg") != "功能函数未执行":
            return return_data

        # template 为空时不加载模板
        if template:
            try:
                return_data["temp"] = await load_template(template)
            except FileNotFoundError as e:
                logger.error(f"加载模板失败: {e}")
                return_data["msg"] = "模板文件缺失，请联系管理员"
                return return_data

        return_data["code"] = 200
        return return_data

    async def _tree_api(self, path: str, params: Dict[str, Any], title: str, subtitle: str = "") -> Dict[str, Any]:
        """结构未公开的接口：把返回数据摊成两列表格渲染成图。"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            rows, truncated = _tree_rows(data)
            self._set_table(return_data, title, ["项目", "内容"], rows, subtitle, "接口返回为空")
            if subtitle and return_data.get("data"):
                return_data["data"]["page_meta"] = subtitle
            if truncated and return_data.get("data"):
                return_data["data"]["note"] = "仅显示前 200 行"

        return await self._request_api(
            path=path,
            params=params,
            processor=processor,
            template="data_list.html",
        )

    def _as_list(self, data: Any) -> list:
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("data", "list", "items", "records"):
                value = data.get(key)
                if isinstance(value, list):
                    return value
        return []

    def _rank_items(self, data: Any, inherit: bool = True) -> list:
        flat = []
        outer = data if isinstance(data, dict) else None
        if outer is not None and outer.get("zone") and not outer.get("zoneName"):
            outer = {**outer, "zoneName": outer["zone"]}
        for item in self._as_list(data):
            if isinstance(item, dict):
                _alias_rank_item(item)
                if outer is not None and inherit:
                    for key in ("server", "serverName", "zoneName", "campName"):
                        value = outer.get(key)
                        if value:
                            item.setdefault(key, value)
                nested = None
                for key in ("data", "list", "items", "records"):
                    value = item.get(key)
                    if isinstance(value, list):
                        nested = value
                        break
                if nested is not None:
                    if inherit:
                        inherited = {
                            key: item[key]
                            for key in ("server", "serverName", "zoneName", "campName")
                            if item.get(key)
                        }
                        for child in nested:
                            if isinstance(child, dict):
                                for key, value in inherited.items():
                                    child.setdefault(key, value)
                    flat.extend(self._rank_items(nested, inherit=inherit))
                else:
                    flat.append(item)
            else:
                flat.append(item)
        return flat

    @staticmethod
    def _clean_newlines(value: Any) -> str:
        return str(value or "").replace("\\n", "\n").replace("\\r", "")

    def _pick(self, item: Any, *keys, default: str = "") -> str:
        if not isinstance(item, dict):
            return default if default else str(item or "")
        for key in keys:
            value = item.get(key)
            if value not in (None, ""):
                return str(value)
        return default

    def _now_text(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _token_error_message(self, raw: Any, kind: str = "token") -> str:
        from .credentials import credential_label
        from .session_policy import current_command_name

        label = credential_label(kind)
        query_id = "查询推送令牌" if kind == "push_token" else "查询接口令牌"
        hint = f"可发送 {current_command_name(self.command_catalog, query_id)} 查看状态。"
        text = str(raw or "").strip()
        if text.startswith("JX3API "):
            return text
        lowered = text.lower()
        if any(key in lowered for key in ("expire", "expired")) or "过期" in text:
            return f"JX3API {label}已过期，请更换或续费后再试。{hint}"
        if any(key in lowered for key in ("quota", "limit", "remaining", "insufficient", "count")) or any(key in text for key in ("次数", "余额", "额度", "用尽", "不足")):
            return f"JX3API {label}次数已用尽，请更换或续费后再试。{hint}"
        if "token" in lowered or "令牌" in text:
            return f"JX3API {label}不可用：{text}。{hint}"
        return text or "接口请求失败"

    def _table_data(self, title: str, columns: list[str], rows: list[list[str]], subtitle: str = "", note: str = "") -> dict:
        return {
            "title": title,
            "subtitle": subtitle or f"更新时间：{self._now_text()}",
            "note": note,
            "columns": columns,
            "rows": rows,
        }

    def _set_table(self, return_data: Dict[str, Any], title: str, columns: list[str], rows: list[list[str]], subtitle: str = "", empty_msg: str = "暂无数据") -> None:
        if not rows:
            return_data["msg"] = empty_msg
            return
        return_data["data"] = self._table_data(title, columns, rows, subtitle)

    def _arena_mode_code(self, mode: str) -> int:
        text = str(mode or "").strip().lower()
        if text in {"", "1", "33", "3v3", "3"}:
            return 1
        if text in {"0", "2", "22", "2v2"}:
            return 0
        if text in {"55", "5v5", "5"}:
            return 2
        return 1

    def _arena_mode_label(self, mode: Any) -> str:
        text = str(mode or "").strip().lower()
        if text in {"0", "2", "22", "2v2"}:
            return "2V2"
        if text in {"2", "5", "55", "5v5"}:
            return "5V5"
        if text in {"1", "3", "33", "3v3"}:
            return "3V3"
        return ""

    @staticmethod
    def _bar_style(bar_class: str) -> str:
        """进度条按覆盖区间返回实际渐变色。"""
        colors = {
            "bar-full": ("#7b4fa0", "#a878c4"),
            "bar-high": ("#2d7a51", "#5aa170"),
            "bar-mid": ("#c9891f", "#e2ab43"),
            "bar-low": ("#b9405f", "#d46f85"),
            "bar-min": ("#7f8894", "#9da6b0"),
        }
        start, end = colors.get(bar_class, ("#d9899f", "#c45c7a"))
        return f"linear-gradient(90deg, {start}, {end})"

    @staticmethod
    def _chinese_date(timestamp: Any) -> str:
        if timestamp in (None, "", 0, "0"):
            return ""
        try:
            value = datetime.fromtimestamp(int(timestamp), ZoneInfo("Asia/Shanghai"))
        except (TypeError, ValueError, OSError) as exc:
            raise ValueError(f"无效时间戳: {timestamp}") from exc

        digits = "零一二三四五六七八九"
        year = "".join(digits[int(char)] for char in f"{value.year:04d}")

        def number(value: int) -> str:
            if value < 10:
                return digits[value]
            if value < 20:
                return "十" + (digits[value - 10] if value % 10 else "")
            tens = digits[value // 10]
            return tens + "十" + (digits[value % 10] if value % 10 else "")

        return f"{year}年{number(value.month)}月{number(value.day)}日"

    @staticmethod
    @lru_cache(maxsize=1)
    def _sand_assets() -> dict[str, str]:
        root = Path(__file__).resolve().parent.parent / "templates" / "img" / "sand"
        return {
            path.stem + ".png": "data:image/webp;base64," + base64.b64encode(path.read_bytes()).decode("ascii")
            for path in sorted(root.glob("*.webp"))
        }

    @staticmethod
    @lru_cache(maxsize=1)
    def _sand_font() -> str:
        path = Path(__file__).resolve().parent.parent / "templates" / "font" / "STXINGKA.woff2"
        return "data:font/woff2;base64," + base64.b64encode(path.read_bytes()).decode("ascii")

    async def shapan(self, server: str) -> Dict[str, Any]:
        """沙盘数据，使用官方 JX3API 并渲染独立战场模板。"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            payload = data if isinstance(data, dict) else {}
            records = payload.get("data")
            if not isinstance(records, list) or not records:
                return_data["msg"] = "暂无沙盘数据"
                return

            if len(records) != len(_SAND_CASTLE_NAMES):
                return_data["msg"] = "沙盘据点数据与模板不一致"
                return

            castles: dict[str, dict[str, Any]] = {}
            for item in records:
                if not isinstance(item, dict):
                    return_data["msg"] = "沙盘据点数据与模板不一致"
                    return
                castle_name = str(item.get("castleName") or "").strip()
                if not castle_name:
                    return_data["msg"] = "沙盘据点数据与模板不一致"
                    return
                try:
                    camp_id = int(item.get("campId"))
                except (TypeError, ValueError):
                    return_data["msg"] = "沙盘数据异常：阵营标识无效"
                    return
                if camp_id not in (1, 2):
                    return_data["msg"] = "沙盘数据异常：阵营标识无效"
                    return
                try:
                    defensive = int(item.get("defendCount"))
                except (TypeError, ValueError):
                    return_data["msg"] = "沙盘数据异常：防守次数无效"
                    return
                if defensive not in (0, 1, 2, 3):
                    return_data["msg"] = "沙盘数据异常：防守次数无效"
                    return
                tong_id = int(item.get("tongId") or 0)
                tong_name = str(item.get("tongName") or "").strip()
                if tong_id == 0 or tong_name == "帮会名" or not tong_name:
                    tong_name = "未占领"
                castles[castle_name] = {
                    "camp_prefix": {1: "浩", 2: "恶"}.get(camp_id, ""),
                    "tong_name": tong_name,
                    "ride_piece": item.get("ridePiece"),
                    "defensive": defensive,
                }

            if set(castles) != _SAND_CASTLE_NAMES:
                return_data["msg"] = "沙盘据点数据与模板不一致"
                return

            return_data["data"] = {
                "zone": str(payload.get("zone") or ""),
                "server": str(payload.get("server") or ""),
                "updateTime": self._chinese_date(payload.get("update")),
                "resetTime": self._chinese_date(payload.get("reset")),
                "castles": castles,
                "assets": self._sand_assets(),
                "font": self._sand_font(),
            }

        return await self._request_api(
            "/sand/records",
            {"server": server, "token": self.token},
            processor,
            "standalone/shapan.html",
        )

    @staticmethod
    def _limit_color_style(maximum: Any) -> str:
        """招收上限按固定档位分配颜色，超出档位的按稳定哈希自动取色。"""
        try:
            max_num = int(str(maximum).strip())
        except (TypeError, ValueError):
            return ""
        if max_num <= 0:
            return ""
        fixed = {
            50: "#b8863b",
            100: "#2d7a51",
            150: "#b96a1f",
            200: "#1f8a70",
            250: "#2b5da6",
            300: "#7b4fa0",
        }
        if max_num in fixed:
            return fixed[max_num]
        palette = (
            "#1d7f8f", "#8a4f7d", "#c96a2e", "#4f7d43",
            "#6b5b9e", "#9a7e2d", "#3f7f9e", "#a0563a",
        )
        mixed = max_num & 0xFFFFFFFFFFFFFFFF
        mixed ^= (mixed >> 30)
        mixed = (mixed * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        mixed ^= (mixed >> 27)
        mixed = (mixed * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        mixed ^= (mixed >> 31)
        return palette[mixed % len(palette)]

    @staticmethod
    def _member_band_class(member: Any) -> str:
        """已收人数按 50/100/150/200/250/300 六档上色，满员由调用方接管。"""
        try:
            member_num = int(str(member).strip())
        except (TypeError, ValueError):
            return ""
        bands = (
            ("member-band-1", 50),
            ("member-band-2", 100),
            ("member-band-3", 150),
            ("member-band-4", 200),
            ("member-band-5", 250),
            ("member-band-6", 300),
        )
        for cls, upper in bands:
            if member_num <= upper:
                return cls
        return "member-band-6"

    @staticmethod
    def _member_cell(member: Any, maximum: Any) -> tuple[str, str, str, str, str]:
        """返回 (实际人数, 人数颜色类, 招收上限, 上限颜色, 人数内联颜色)。"""
        if maximum in (None, "") or member in (None, ""):
            return "", "", "", "", ""
        try:
            member_num = int(str(member).strip())
            max_num = int(str(maximum).strip())
        except (TypeError, ValueError):
            return "", "", "", "", ""
        limit_style = JX3APIService._limit_color_style(max_num)
        if max_num <= 0:
            return str(member_num), "", str(max_num), limit_style, limit_style
        if member_num >= max_num:
            return str(member_num), "member-full", str(max_num), limit_style, limit_style
        return (
            str(member_num),
            JX3APIService._member_band_class(member_num),
            str(max_num),
            limit_style,
            "",
        )

    def _wanted_mode(self, mode: str) -> int:
        text = str(mode or "").strip()
        if text in {"2", "私密"}:
            return 2
        return 1

    # --- 业务功能函数 ---
    async def helps(self, display_name: str = "", server: str = "") -> Dict[str, Any]:
        """帮助"""
        from .command_catalog import HELP_EXCLUDED_COMMAND_IDS, help_rows
        return_data = self._init_return_data()
        
        # 加载模板
        try:
            return_data["temp"] = await load_template("helps.html")
        except FileNotFoundError as e:
            logger.error(f"加载模板失败: {e}")
            return_data["msg"] = "系统错误：模板文件不存在"
            return return_data
        catalog = getattr(self, "command_catalog", None)
        page_meta = " · ".join(part for part in (display_name, server) if part)
        update_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        page_meta = " · ".join(part for part in (page_meta, update_time) if part)
        return_data["data"] = {
            "rows": help_rows(catalog, exclude_ids=HELP_EXCLUDED_COMMAND_IDS),
            "display_name": display_name,
            "server": server,
            "page_meta": page_meta,
            "update_time": update_time,
        }
        return_data["code"] = 200
   
        return return_data

    async def notice_manage(self, display_name: str, server: str, enabled) -> Dict[str, Any]:
        """通知管理"""
        from .event_catalog import build_notice_view
        return_data = self._init_return_data()
        try:
            return_data["temp"] = await load_template("notice.html")
        except FileNotFoundError as e:
            logger.error(f"加载模板失败: {e}")
            return_data["msg"] = "系统错误：模板文件不存在"
            return return_data
        from .session_policy import current_command_name
        view = build_notice_view(display_name, server, enabled, getattr(self, "push_names", {}) or {})
        view["open_command"] = current_command_name(getattr(self, "command_catalog", None), "打开")
        view["close_command"] = current_command_name(getattr(self, "command_catalog", None), "关闭")
        view["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return_data["data"] = view
        return_data["code"] = 200
        return return_data


    async def richang(self, mode: str, num: int) -> Dict[str, Any]:
        """活动日历"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            if mode == "list":
                today = data.get("today") or {}
                total = data.get("total") or []

                items = [
                    {
                        "en": False,
                        "compare": "",
                        "date": "",
                        "war": "",
                        "battle": "",
                    }
                    for _ in range(week_to_num(today.get("week", "")) or 0)
                ]

                items.extend(
                    {
                        "en": True,
                        "compare": compare_date_str(item.get("date", "")),
                        "date": item.get("date", ""),
                        "war": item.get("war", ""),
                        "battle": item.get("battle", ""),
                    }
                    for item in total
                    if isinstance(item, dict)
                )

                return_data["data"]["items"] = items
                return_data["data"]["today"] = today
                return_data["data"]["scope"] = f"未来 {num} 天"
                return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                return

            weekly = data.get("weekly") or {}

            return_data["data"] = (
                f"{data.get('date', '')} 星期{data.get('week', '')}\n"
                f"大战：{data.get('war', '')}\n"
                f"战场：{data.get('battle', '')}\n"
                f"阵营：{data.get('orecar', '')}\n"
                f"宗门：{data.get('school', '')}\n"
                f"驰援：{data.get('rescue', '')}\n"
                f"【宠物福缘】\n{', '.join(data.get('lucky') or [])}\n"
                f"【家园声望 · 加倍道具】\n{', '.join(data.get('card') or [])}\n"
                f"【武林通鉴 · 公共任务】\n{', '.join(weekly.get('conn') or [])}\n"
                f"【武林通鉴 · 团队秘境】\n{', '.join(weekly.get('raid') or [])}\n"
            )

        return await self._request_api(
            path="/active/calendar",
            params={"mode": mode, "num": num},
            processor=processor,
            template="richangyuche.html" if mode == "list" else None,
        )

    
    async def xingxiashijian(self,name: str) -> Dict[str, Any]:
        """地图活动"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("desc"):
                        item["desc"] = self._clean_newlines(item.get("desc"))
            return_data["data"]["items"] = data
            return_data["data"]["name"] = name
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        return await self._request_api(
            path="/active/celebs",
            params={ "name": name},
            processor=processor,
            template="xingxiashijian.html"
        )


    async def benrichitu(self) -> Dict[str, Any]:
        """本日赤兔"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            if not data or not isinstance(data, list):
                return_data["data"] = "今日赤兔 暂无数据"
                return 
            
            result_lines = ["今日赤兔"]
            for item in data:
                result_lines.extend([
                    f"时间：{item['date']}",
                    f"区服：{item['server']}",
                    f"地图：{item['mapName']}",
                ])

            return_data["data"] = "\n".join(result_lines).rstrip()
            
        return await self._request_api(
            path="/chitu/records",
            params={"token": self.token},
            processor=processor,
            template=""
        )        


    async def benzhouchitu(self) -> Dict[str, Any]:
        """本周赤兔"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            if not data or not isinstance(data, list):
                return_data["data"] = "本周赤兔 暂无数据"
                return 
            
            result_lines = ["本周赤兔"]
            for item in data:
                result_lines.extend([
                    f"时间：{item['date']}",
                    f"区服：{item['server']}",
                    f"地图：{item['mapName']}",
                ])

            return_data["data"] = "\n".join(result_lines).rstrip()
            
        return await self._request_api(
            path="/chitu/week/records",
            params={"token": self.token},
            processor=processor,
            template=""
        )  


    async def yanhuachaxun(self, server: str, name:str ) -> Dict[str, Any]:
        """烟花记录"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            for item in data:
                item["time"] = format_time(item.get("time"))

            return_data["data"]["list"] = data
            return_data["data"]["server"] = server
            return_data["data"]["item_name"] = name
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return_data["data"]["roleName"] = name
            
        return await self._request_api(
            path="/firework/records",
            params={"token": self.token,"name": name, "server": server},
            processor=processor,
            template="yanhuan.html"
        )  

    def _ranch_notice(self, title: str, maps: dict, note: str, server: str = "") -> str:
        heading = f"{server} · {title}" if server else title
        lines = [heading]
        preferred = ["阴山大草原", "黑戈壁", "鲲鹏岛", "龙泉府 / 进图（21:10）"]
        names = [name for name in preferred if name in maps] or list(maps.keys())
        for name in names:
            lines.append("--------------------------------")
            lines.append(str(name))
            values = maps.get(name) or []
            if isinstance(values, str):
                values = [values]
            if values:
                lines.extend(str(item) for item in values if str(item).strip())
            else:
                lines.append("时间尚久，无法预知。")
        note = str(note or "").strip()
        disclaimer = "数据仅供参考，请以游戏内为准。"
        if note:
            lines.append("--------------------------------")
            lines.append(note)
            if disclaimer not in note:
                lines.append("")
                lines.append(disclaimer)
        else:
            lines.append("")
            lines.append(disclaimer)
        return "\n".join(lines)


    async def shuma(self,server:str) -> Dict[str, Any]:
        """刷马"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:    
            return_data["data"] = self._ranch_notice(
                "马场预告",
                data if isinstance(data, dict) else {},
                "",
            )
            
        return await self._request_api(
            path="/ranch/chat",
            params={"token": self.token, "server": server},
            processor=processor,
            template=""
        )  


    async def machang(self, server: str, expired: int) -> Dict[str, Any]:
        """马场"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = self._ranch_notice(
                "马场事件",
                data.get("data") or {} if isinstance(data, dict) else {},
                str(data.get("note") or "").strip() if isinstance(data, dict) else "",
                str(data.get("server") or "").strip() if isinstance(data, dict) else "",
            )
            
        return await self._request_api(
            path="/ranch/records",
            params={"token": self.token, "server": server, "expired": expired},
            processor=processor,
            template=""
        )  


    async def zhanji(self, name: str, server:str, mode:str) -> Dict[str, Any]:
        """战绩"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            history = data.get("history") or []
            for item in history:
                if not isinstance(item, dict):
                    continue
                raw_won = item.get("won")
                if isinstance(raw_won, str):
                    item["won"] = raw_won.strip().lower() in ("1", "true", "yes", "是", "胜利")
                else:
                    item["won"] = bool(raw_won)
                try:
                    item["mmr"] = int(str(item.get("mmr") or 0).strip() or 0)
                except (TypeError, ValueError):
                    item["mmr"] = 0
                item["pvp_type_text"] = self._arena_mode_label(item.get("pvpType"))
            return_data["data"] = data
            return_data["data"]["server"] = server
            return_data["data"]["roleName"] = name
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return_data["data"]["mode"] = mode
            return_data["data"]["mode_label"] = self._arena_mode_label(mode)
            
        return await self._request_api(
            path="/arena/recent",
            params={"server": server, "name":name, "mode":mode, "token": self.token, "ticket": self.ticket},
            processor=processor,
            template="zhanji.html"
        )  


    async def mingjianpaihang(self, limit: str, mode:str) -> Dict[str, Any]:
        """名剑排行"""
        requested_limit = int(limit)
        limit = max(1, min(requested_limit, 100))
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and not item.get("score") and item.get("matchScore"):
                        item["score"] = item["matchScore"]
            return_data["data"]["lists"] = data
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if requested_limit > 100:
                return_data["data"]["page_note"] = "仅展示前 100 条"
            
        return await self._request_api(
            path="/arena/awesome",
            params={"limit": limit, "mode":mode, "token": self.token, "ticket": self.ticket},
            processor=processor,
            template="mingjianpaihang.html"
        )          


    async def mingjiantongji(self, mode: str) -> Dict[str, Any]:
        """名剑统计"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = {
                "items": data,
                "mode": mode,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            return_data["data"]["mode_label"] = self._arena_mode_label(mode)
            
        return await self._request_api(
            path="/arena/schools",
            params={"mode": mode, "token": self.token, "ticket": self.ticket},
            processor=processor,
            template="mingjiantongji.html"
        )         


    async def rank_statistical(self, name: str, server: str) -> Dict[str, Any]:
        """排行榜单"""
        GUILD_RANK_NAMES = {
            "本周恶人五十强",
            "本周浩气五十强",
            "赛季恶人五十强",
            "赛季浩气五十强",
            "上周恶人五十强",
            "上周浩气五十强",
            "浩气神兵宝甲五十强",
            "恶人神兵宝甲五十强",
            "浩气爱心帮会五十强",
            "恶人爱心帮会五十强",
        }
        GUILD_LIMIT_NAMES = {
            "浩气神兵宝甲五十强",
            "恶人神兵宝甲五十强",
            "浩气爱心帮会五十强",
            "恶人爱心帮会五十强",
        }
        GUILD_WEEKLY_NAMES = {
            "本周恶人五十强",
            "本周浩气五十强",
            "赛季恶人五十强",
            "赛季浩气五十强",
        }
        if name in GUILD_LIMIT_NAMES:
            template_name = "rank_tong1.html"
        elif name in GUILD_WEEKLY_NAMES:
            template_name = "rank_tong0.html"
        elif name in GUILD_RANK_NAMES:
            template_name = "rank_tong2.html"
        else:
            template_name = "rank_role.html"
        category = (RANK_NAME_INDEX.get(name) or ("个人排行", "name"))[0]
        if category in ("绝境战场", "据点贡献"):
            template_name = "data_list.html"

        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            payload = data if isinstance(data, dict) else {}
            items = payload.get("data", data if isinstance(data, list) else [])
            if not isinstance(items, list):
                items = []
            limit = 100 if "一百强" in name else 50
            items = items[:limit]
            for item in items:
                if isinstance(item, dict):
                    _alias_rank_item(item)
                    if category == "据点贡献":
                        item.setdefault("totalScore", item.get("contribution"))
            if name in GUILD_WEEKLY_NAMES:
                for item in items:
                    if isinstance(item, dict):
                        item["member_count"], item["member_class"], item["member_limit"], item["member_limit_style"], item["member_count_style"] = self._member_cell(
                            item.get("memberCount"), item.get("maxMemberCount")
                        )
            elif name in GUILD_LIMIT_NAMES:
                for item in items:
                    if isinstance(item, dict):
                        limit_value = item.get("maxLimit")
                        item["limit_display"] = str(limit_value) if limit_value not in (None, "") else "-"
                        item["limit_style"] = self._limit_color_style(limit_value)
            rank_name = name
            page_kicker = "GUILD SEASON" if "赛季" in rank_name else "GUILD LAST" if "上周" in rank_name else "GUILD WEEKLY" if "本周" in rank_name else ""
            if category == "绝境战场":
                page_kicker = "BATTLE RANK"
            elif category == "据点贡献":
                page_kicker = "CASTLE RANK"
            if category == "绝境战场":
                rows = [
                    [
                        self._pick(item, "rank", default=str(index)),
                        self._pick(item, "name", default="-"),
                        self._pick(item, "tongName", default="-"),
                        self._pick(item, "AVRG_EQUIP_SCORE", default="-"),
                        self._pick(item, "KILL_COUNT", default="0"),
                        self._pick(item, "TOTAL_DAMAGE", default="0"),
                    ]
                    for index, item in enumerate(items, 1)
                    if isinstance(item, dict)
                ]
                self._set_table(
                    return_data, rank_name, ["排名", "角色", "帮会", "平均装分", "击杀", "总伤害"],
                    rows, f"{server or '全服'} · 更新时间：{self._now_text()}", "暂无排行数据",
                )
                return
            if category == "据点贡献":
                rows = [
                    [
                        str(index),
                        self._pick(item, "name", default="-"),
                        self._pick(item, "tongName", default="-"),
                        self._pick(item, "level", default="-"),
                        self._pick(item, "contribution", "totalScore", default="0"),
                    ]
                    for index, item in enumerate(items, 1)
                    if isinstance(item, dict)
                ]
                self._set_table(
                    return_data, rank_name, ["排名", "角色", "帮会", "等级", "贡献"],
                    rows, f"{server or '全服'} · 更新时间：{self._now_text()}", "暂无排行数据",
                )
                return
            return_data["data"] = {
                "items": items,
                "server": server,
                "rank_name": rank_name,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "page_kicker": page_kicker,
            }

        return await self._request_api(
            path=_RANK_ENDPOINTS.get(category, "/rank/records"),
            params={"server": server, "name": name, "token": self.token},
            processor=processor,
            template=template_name
        )   


    async def zhengyingpaimai(self, server: str, name: str, limit: int) -> Dict[str, Any]:
        """阵营拍卖"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            for item in data:
                item["time"] =  format_time(item["time"])
                amount_text = str(item.get("itemAmount") or "").replace(",", "").strip()
                amount_value = 0.0
                if "万" in amount_text:
                    try:
                        amount_value = float(amount_text.replace("金", "").replace("万", "").strip()) * 10000
                    except (TypeError, ValueError):
                        amount_value = 0.0
                else:
                    try:
                        amount_value = float(amount_text.replace("金", "").strip() or 0)
                    except (TypeError, ValueError):
                        amount_value = 0.0
                item["amount_value"] = amount_value
                name_text = str(item.get("itemName") or "").strip()
                item["item_color"] = f"item-color-{sum(ord(char) for char in name_text) % 6}" if name_text else "item-color-0"
            return_data["data"]["list"] = data
            return_data["data"]["server"] = server
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
        return await self._request_api(
            path="/auction/records",
            params={"server": server, "name": name, "limit": limit, "token": self.token},
            processor=processor,
            template="zhengyingpaimai.html"
        )           


    async def dilujilu(self, server: str) -> Dict[str, Any]:
        """的卢拍卖"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            for item in data:
                item["refreshTime"] = format_time(item["refreshTime"]) 
                item["captureTime"] = format_time(item["captureTime"])
                item["auctionTime"] = format_time(item["auctionTime"])
            return_data["data"]["list"] = data
            return_data["data"]["server"] = server
            
        return await self._request_api(
            path="/steed/records",
            params={"server": server, "token": self.token},
            processor=processor,
            template="dilujilu.html"
        ) 


    async def jinjia(self, server: str, limit:str) -> Dict[str, Any]:
        """金价行情"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = [dict(item) for item in data if isinstance(item, dict)]
            platforms = ("tieba", "wanbaolou", "dd373", "uu898", "5173", "7881")
            for item in items:
                prices = {}
                for key in platforms:
                    try:
                        value = float(str(item.get(key) or "0"))
                    except (TypeError, ValueError):
                        value = 0.0
                    if value > 0:
                        prices[key] = value
                if prices:
                    lowest = min(prices.values())
                    item["lowest_platform"] = next(key for key, value in prices.items() if value == lowest)
                    item["lowest_price"] = f"{lowest:.2f}"
                else:
                    item["lowest_platform"] = ""
                    item["lowest_price"] = "-"
            return_data["data"]["items"] = items
            return_data["data"]["server"] = server
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
        return await self._request_api(
            path="/trade/demon",
            params={"server": server, "limit": limit, "token": self.token},
            processor=processor,
            template="jinjia.html"
        ) 


    async def wujia(self, Name: str, server:str) -> Dict[str, Any]:
        """物价查询"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            return_data["data"] = data
            if isinstance(return_data["data"], dict):
                return_data["data"]["item_name"] = Name
                return_data["data"]["server"] = server
                return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
        return await self._request_api(
            path="/trade/records",
            params={"name": Name,"token": self.token, "server": server},
            processor=processor,
            template="wujia.html"
        ) 

    async def wujia_houxuan(self, name: str) -> tuple[list[dict], str]:
        """物价候选：外观名模糊搜索，返回（候选列表, 失败提示）。"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items: list[dict] = []
            seen: set[str] = set()
            for item in self._as_list(data):
                candidate = self._pick(item, "name")
                if not candidate or candidate in seen:
                    continue
                seen.add(candidate)
                items.append({
                    "name": candidate,
                    "alias": self._pick(item, "alias", "wblalias"),
                    "category": self._pick(item, "category", "class", "subclass"),
                })
            return_data["data"] = items[:50]

        result = await self._request_api(
            path="/trade/item/search",
            params={"name": name, "token": self.token},
            processor=processor,
            template=""
        )
        if result.get("code") != 200:
            return [], str(result.get("msg") or "")
        return list(result.get("data") or []), ""


    async def chengbeng(self, Name: str, server:str) -> Dict[str, Any]:
        """配方成本"""
        # 数据处理
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = data
            if isinstance(return_data["data"], dict):
                return_data["data"]["item_name"] = Name
                return_data["data"]["server"] = server
                return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
        return await self._request_api(
            path="/trade/manufacture",
            params={"name": Name,"token": self.token, "server": server},
            processor=processor,
            template="chengbeng.html"
        ) 

    async def bianhao(self, id: str) -> Dict[str, Any]:
        """编号搜索"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            if not isinstance(data, dict):
                return_data["data"] = "账号角色数据格式错误"
                return

            data = data.get("data", data)

            if not isinstance(data, dict):
                return_data["data"] = "账号角色数据为空"
                return

            detail = str(data.get("replyContent") or "")
            detail = re.sub(r"<br\s*/?>", "\n", detail, flags=re.IGNORECASE)
            detail = re.sub(r"<[^>]+>", "", detail)
            detail = html.unescape(detail).strip()

            trade_status = {
                1: "公示中",
                2: "出售中",
                3: "出售中",
                4: "已售出",
                5: "已下架",
            }.get(data.get("tradeStatus"))
            if not trade_status:
                trade_status = str(data.get("tradeStatus") or "")

            update_price_lines = []
            for index, item in enumerate(data.get("updatePrices") or [], start=1):
                if not isinstance(item, dict):
                    continue
                update_time = item.get("updateTime")
                if update_time in (None, ""):
                    continue
                try:
                    when = format_time(int(update_time) // 1000)
                except (TypeError, ValueError):
                    continue
                price = item.get("updatePrice")
                price_text = f"{price} 元" if price not in (None, "") else ""
                update_price_lines.append(f"{index}. {when}：{price_text}".rstrip("：").strip())

            def field(label, raw):
                text = "" if raw in (None, "") else str(raw)
                return f"{label}：{text}" if text else ""

            role_lines = [
                field("区服", data.get("serverName")),
                field("角色", data.get("roleName")),
                field("等级", data.get("roleLevel")),
                field("门派", data.get("forceName")),
                field("体型", data.get("bodyName")),
                field("阵营", data.get("campName")),
            ]
            account_lines = [
                field("装备分数", data.get("equipScore")),
                field("江湖资历", data.get("seniorityNum")),
                field("约见次数", data.get("meetingNum")),
                field("关注人数", data.get("followNum")),
            ]
            trade_lines = [
                field("挂牌价格", data.get("priceNum")),
                field("交易状态", trade_status),
                field("商品编号", data.get("id")),
            ]
            reply_time = data.get("replyTime")
            if reply_time not in (None, ""):
                try:
                    trade_lines.append(f"发布时间：{format_time(int(reply_time))}")
                except (TypeError, ValueError):
                    pass

            sections = []
            if data.get("replyTitle") not in (None, ""):
                sections.append(f"【万宝楼账号】\n{data.get('replyTitle')}")
            if any(role_lines):
                sections.append("【角色信息】\n" + "\n".join(line for line in role_lines if line))
            if any(account_lines):
                sections.append("【账号数据】\n" + "\n".join(line for line in account_lines if line))
            if any(trade_lines):
                sections.append("【交易信息】\n" + "\n".join(trade_lines))
            if update_price_lines:
                sections.append("【调价记录】\n" + "\n".join(update_price_lines))
            else:
                sections.append("【调价记录】\n暂无调价记录")
            if detail:
                sections.append(f"【账号详情】\n{detail}")

            return_data["data"] = "\n\n".join(sections) if sections else "账号角色数据为空"

        return await self._request_api(
            path="/trade/wanbaolou",
            params={"id": id, "token": self.token},
            processor=processor,
            template=""
        )

    async def bangzhanjilu(self, server: str) -> Dict[str, Any]:
        """帮战记录"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = []
            guilds = []
            active = {}
            ongoing = 0
            for raw in data or []:
                item = dict(raw)
                start_raw = item.get("startTime")
                end_raw = item.get("endTime")
                duration_raw = item.get("durationSeconds")
                start_text = format_short_time(start_raw)
                end_text = format_short_time(end_raw)
                ongoing_row = not bool(end_text)
                if ongoing_row:
                    ongoing += 1
                    end_text = "-"
                item["startTime"] = start_text
                item["endTime"] = end_text
                item["durationText"] = format_duration(duration_raw)
                item["ongoing"] = ongoing_row
                attacker = item.get("declaringName") or item.get("declaringTongName") or ""
                defender = item.get("acceptingName") or item.get("acceptingTongName") or ""
                item["declaringName"] = attacker
                item["acceptingName"] = defender
                for name in (attacker, defender):
                    if name and name not in guilds:
                        guilds.append(name)
                if attacker:
                    active[attacker] = active.get(attacker, 0) + 1
                items.append(item)
            hottest = ""
            hottest_count = 0
            if active:
                hottest, hottest_count = max(active.items(), key=lambda pair: pair[1])
            now_text = datetime.now().strftime("%m/%d %H:%M")
            return_data["data"] = {
                "items": items,
                "server": server,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "match_count": len(items),
                "ongoing_count": ongoing,
                "guild_count": len(guilds),
                "hottest_guild": hottest,
                "hottest_count": hottest_count,
                "short_time": now_text,
            }
            
        return await self._request_api(
            path="/battle/records",
            params={"server": server},
            processor=processor,
            template="bangzhanjilu.html"
        ) 


    async def zhueevent(self,server: str,limit: str) -> Dict[str, Any]:
        """诛恶事件"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            for item in data:
                item["time"] = format_time(item["time"])

            return_data["data"] = {
                "items": data,
                "server": server,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            
        return await self._request_api(
            path="/wicked/records",
            params={"token": self.token, "server": server, "limit": limit},
            processor=processor,
            template="zhueevent.html"
        ) 



    def _card_update_text(self, ts) -> str:
        try:
            value = int(ts)
        except (TypeError, ValueError):
            return ""
        if value > 10_000_000_000:
            value //= 1000
        try:
            from zoneinfo import ZoneInfo
            dt = datetime.fromtimestamp(value, tz=ZoneInfo("Asia/Shanghai"))
        except (OSError, OverflowError, ValueError):
            return ""
        return dt.strftime("%m/%d %H:%M")

    async def _proxied_image(self, url: str):
        """下载远程图片转 base64 发送，避免框架直连拉取被拦；失败时退回 URL。"""
        raw = await self._api.get_bytes(url)
        if raw:
            return Comp.Image.fromBase64(base64.b64encode(raw).decode())
        return Comp.Image.fromURL(url)

    async def jueshemingpian(self, server: str, name: str) -> Dict[str, Any]:
        """角色名片"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            url = data.get("showAvatar")
            if not url:
                return_data["msg"] = "未获取到名片图片"
                return return_data

            zone_name = data.get("zoneName") or ""
            server_name = server
            role_name = name
            show_like = data.get("showLike", 0)
            title = " · ".join(part for part in (zone_name, server_name, role_name) if part)
            updated = self._card_update_text(data.get("cacheTime"))
            like_line = f"获赞 {show_like} 次"
            if updated:
                like_line = f"{like_line} · 数据更新于 {updated}"
            msg = f"{title}\n{like_line}"

            return_data["data"] = [
                Comp.Plain(msg),
                await self._proxied_image(url),
            ]

        return await self._request_api(
            path="/card/detail",
            params={"server": server, "name": name, "token": self.token},
            processor=processor,
            template=""
        ) 


    async def shuijimingpian(self, server:str, force: str, body:str,) -> Dict[str, Any]:
        """随机名片"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            url = data.get("showAvatar")
            if not url:
                return_data["msg"] = "未获取到名片图片"
                return return_data

            zone_name = data.get("zoneName") or ""
            server_name = data.get("serverName") or ""
            role_name = data.get("roleName") or ""
            msg = " · ".join(part for part in (zone_name, server_name, role_name) if part)

            return_data["data"] = [
                Comp.Plain(msg),
                await self._proxied_image(url),
            ]

        return await self._request_api(
            path="/card/random",
            params={"server": server, "body": body, "force":force, "token": self.token},
            processor=processor,
            template=""
        ) 


    async def shuoyoumingpian(self, server: str, name: str) -> Dict[str, Any]:
        """名片历史：全量名片逐张直发，不渲染、不带文字。"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            images = []
            for m in data:
                url = m.get("showAvatar")

                if not url:
                    logger.warning(f"第{m.get('showIndex')}张名片缺少图片URL，已跳过")
                    continue

                images.append(await self._proxied_image(url))

            if not images:
                return_data["msg"] = "未获取到有效的名片数据"
                return return_data

            return_data["data"] = images

        return await self._request_api(
            path="/card/records",
            params={"server": server, "name": name, "token": self.token},
            processor=processor,
            template=""
        )


    async def qiyuhuizong(self, server: str, num: int) -> Dict[str, Any]:
        """奇遇汇总"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            for item in data:
                latest = item.get("last")
                item["latest_name"] = latest.get("name")
                item["latest_time"] = format_time(latest.get("time"))

            return_data["data"] = {
                "items": data,
                "server": server,
                "num": num,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            
        return await self._request_api(
            path="/event/collect",
            params={"server": server, "num": num, "token": self.token},
            processor=processor,
            template="qiyuhuizong.html"
        ) 




    async def jinqiqiyu(self, server: str, limit: int) -> Dict[str, Any]:
        """近期奇遇"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            for item in data:
                item["time"] = format_time(item.get("time"))

            return_data["data"] = {
                "items": data,
                "server": server,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

        return await self._request_api(
            path="/event/recent",
            params={"server": server, "limit": limit, "token": self.token},
            processor=processor,
            template="jinqiqiyu.html"
        ) 

    
    async def juesheqiyu(self, server: str, name: str, full: int) -> Dict[str, Any]:
        """角色奇遇"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            buckets: Dict[str, list] = {"1": [], "2": [], "3": []}

            for item in data:
                if not isinstance(item, dict):
                    continue
                if str(item.get("event") or "").strip() in IGNORED_SERENDIPITY_EVENTS:
                    continue
                try:
                    level = int(item.get("level") or 0)
                except (TypeError, ValueError):
                    continue
                if str(level) not in buckets:
                    continue

                # 未触发以 status 判定；已触发但无时间戳的记录仍然算已触发
                try:
                    status = int(item.get("status"))
                except (TypeError, ValueError):
                    status = None
                try:
                    timestamp = int(item.get("time") or 0)
                except (TypeError, ValueError):
                    timestamp = 0

                if status is None:
                    pending = timestamp <= 0
                else:
                    pending = status == 0
                item["pending"] = pending
                if not pending and timestamp > 0:
                    item["time"] = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
                else:
                    item["time"] = ""
                buckets[str(level)].append(item)

            # 已触发的保持上游顺序在前，未触发的统一置后
            for key, target in (("1", "ptqy"), ("2", "jsqy"), ("3", "cwqy")):
                items = buckets[key]
                done = [row for row in items if not row["pending"]]
                todo = [row for row in items if row["pending"]]
                return_data["data"][target] = done + todo
                # 标题显示「已出-未出」
                return_data["data"][f"{target}_done"] = len(done)
                return_data["data"][f"{target}_todo"] = len(todo)
            return_data["data"]["server"] = server
            return_data["data"]["roleName"] = name

        return await self._request_api(
            path="/event/records",
            params= {"server": server, "name": name, "full": full, "token": self.token},
            processor=processor,
            template="juesheqiyu.html"
        ) 


    async def role_school(self, server: str, name: str) -> str:
        """角色当前门派（forceName），用于标题区的门派图标；失败返回空串。"""
        try:
            data = await self._base_request(
                "/role/detail",
                params={"server": server, "name": name, "token": self.token},
                out="data",
            )
        except Exception:
            logger.exception("获取角色门派失败")
            return ""
        if not isinstance(data, dict):
            return ""
        return str(data.get("forceName") or "").strip()


    async def qiyutongji(self, name: str, server: str, limit: int) -> Dict[str, Any]:
        """奇遇统计"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            for item in data:
                item["time"] = format_time(item.get("time"))

            return_data["data"] = {
                "items": data,
                "server": server,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "qiyuname": name
            }

        return await self._request_api(
            path="/event/statistics",
            params={"name": name, "server": server, "limit": limit, "token": self.token},
            processor=processor,
            template="qiyuliebiao.html"
        ) 


    async def jingnai(self, name: str, server: str) -> Dict[str, Any]:
        """角色百战"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            items = data.get("skillList", [])
            if not isinstance(items, list) or not items:
                return_data["msg"] = "未查询到技能信息"
                return return_data

            color_map = {
                7: "黑色",
                6: "紫色",
                5: "红色",
                4: "绿色",
                3: "蓝色",
                2: "黄色",
                0: "无",
            }

            for item in items:
                if not isinstance(item, dict):
                    continue

                color = item.get("nColor")
                try:
                    color_key = int(color)
                except (TypeError, ValueError):
                    color_key = None
                item["skill_color_text"] = color_map.get(color_key, str(color) if color is not None else "")

            return_data["data"] = {
                "server": server,
                "role_name": name,
                "skill_energy": data.get("skillEnergy", ""),
                "skill_stamina": data.get("skillStamina", ""),
                "skill_count": data.get("skillCount", len(items)),
                "items": items,
                "update_time": format_time(data.get("updateTime")) or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }

        return await self._request_api(
            path="/monster/records",
            params={"server": server, "name": name, "token": self.token},
            processor=processor,
            template="jingnai.html"
        ) 


    async def baizhan(self) -> Dict[str, Any]:
        """百战首领"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            if isinstance(data.get("list"), list):
                for item in data["list"]:
                    payload = item.get("data") if isinstance(item.get("data"), dict) else {}
                    effects = payload.get("list")
                    if not isinstance(effects, list):
                        continue
                    colored = []
                    for text in effects:
                        text = str(text or "").strip()
                        if not text:
                            continue
                        if "胜利" in text:
                            color_class = "effect-win"
                        elif "失败" in text:
                            color_class = "effect-lose"
                        else:
                            color_index = sum(ord(char) for char in text) % 8
                            color_class = f"effect-{color_index}"
                        colored.append({"text": text, "class": color_class})
                    payload["list"] = colored
            return_data["data"] = data
            return_data["data"]["start"] = format_time(data["start"])
            return_data["data"]["end"] = format_time(data["end"])
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            layers = data.get("list") or []
            if isinstance(layers, list) and layers:
                root = int(len(layers) ** 0.5)
                if root * root < len(layers):
                    root += 1
                return_data["data"]["columns"] = max(5, root)   

        return await self._request_api(
            path="/monster/forward",
            params= { "token": self.token},
            processor=processor,
            template="baizhan.html"
        ) 


    async def raid_rewards(self, name: str = "", boss: str = "") -> Dict[str, Any]:
        """副本掉落"""
        params: Dict[str, Any] = {"token": self.token}
        if name:
            params["name"] = name
        if boss:
            params["boss"] = boss
        return await self._tree_api("/raid/rewards", params, "副本掉落", " · ".join(p for p in (name, boss) if p))


    async def raid_simulate(self, name: str = "", boss: str = "") -> Dict[str, Any]:
        """模拟黑本"""
        params: Dict[str, Any] = {"token": self.token}
        if name:
            params["name"] = name
        if boss:
            params["boss"] = boss
        return await self._tree_api("/raid/simulate", params, "模拟黑本", " · ".join(p for p in (name, boss) if p))


    async def trial_simulate(self, count: str = "", levels: str = "") -> Dict[str, Any]:
        """试炼翻牌"""
        count_text = str(count or "").strip()
        if count_text and not count_text.isdigit():
            # 允许只填层数：首个参数不是数字时按层数处理
            levels = levels or count_text
            count_text = ""
        count_value = int(count_text) if count_text else 3
        if not 1 <= count_value <= 20:
            raise ValueError("翻牌次数仅支持 1 到 20")
        params: Dict[str, Any] = {"token": self.token, "count": count_value}
        levels = str(levels or "").strip()
        if levels:
            params["levels"] = levels
        return await self._tree_api("/trial/simulate", params, "试炼翻牌", f"{levels} 层" if levels else "")


    async def chengjiuchaxun(self, server:str, role:str, name:str = "") -> Dict[str, Any]:
        """成就查询"""
        # /role/achievement 只认 name=角色名，已不支持按成就名筛选；name 仅为兼容旧调用保留。
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = data
            if isinstance(return_data["data"], dict):
                return_data["data"]["server"] = server
                return_data["data"]["roleName"] = role
                return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        return await self._request_api(
            path="/role/achievement",
            params= {"server": server, "name": role, "token": self.token},
            processor=processor,
            template="chengjiu.html"
        ) 


    async def jueshe(self,server: str, name: str) -> Dict[str, Any]:
        """角色详情"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            role_history = data.get("roleHistory") or {}
            role_names = role_history.get("roleNames") or []
            tong_names = role_history.get("TongNames") or []

            history_names = []
            for item in role_names:
                if isinstance(item, dict) and item.get("name"):
                    if item.get("name") not in history_names:
                        history_names.append(item.get("name"))
            
            history_tongs = []
            for item in tong_names:
                if isinstance(item, dict) and item.get("name") and item.get("name") not in history_tongs:
                    history_tongs.append(item.get("name"))
            role = name
            return_data["data"] = (
                f"{role} · 详细信息：\n"
                f"所属服务器：{data.get('zoneName') or ''} · {data.get('serverName') or ''}\n"
                f"角色体型：{data.get('forceName') or ''} · {data.get('bodyName') or ''}\n"
                f"角色阵营：{data.get('campName') or ''}\n"
                f"角色帮会：{data.get('tongName') or ''}\n"
                f"角色标识：{data.get('roleId') or ''}\n"
                f"全服标识：{data.get('globalId') or data.get('globalRoleId') or ''}\n"
                f"历史名称：{'、'.join(history_names)}\n"
                f"历史帮会：{'、'.join(history_tongs)}"
            )

        return await self._request_api(
            path="/role/detail",
            params= {"server": server, "name": name, "token": self.token},
            processor=processor,
            template=""
        ) 


    async def role_online_status(self, server: str, name: str) -> Dict[str, Any]:
        """角色在线状态，需接口令牌与推栏标识"""
        return_data = self._init_return_data()
        self._last_transport_error = ""
        if not self._api:
            return_data["msg"] = "网络请求失败，请稍后再试"
            return return_data
        data = await self._api.post(
            f"{self.base_url}/role/online/status",
            data={"ticket": self.ticket, "query": [{"server": server, "name": name}]},
            headers={"token": self.token},
        )
        if isinstance(data, dict) and data.get("_error"):
            failure = credential_failure(data.get("_error"), data.get("_code"))
            if failure:
                kind, reason = failure
                raise CredentialRuntimeError(kind, credential_message(kind, reason))
            if data.get("_code") == 404:
                return_data["msg"] = "未查询到该角色，请确认区服与角色名"
                return return_data
            return_data["msg"] = f"接口返回：{data.get('_error')}"
            return return_data
        if data is None:
            self._last_transport_error = str(
                getattr(self._api, "last_error", "") or "网络请求失败，请稍后再试"
            )
            return_data["msg"] = self._last_transport_error
            return return_data
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            return_data["msg"] = "未查询到该角色，请确认区服与角色名"
            return return_data
        item = items[0] if isinstance(items[0], dict) else {}
        if bool(item.get("gameLogin")):
            status = "游戏在线"
        elif bool(item.get("appLogin")):
            status = "App在线"
        else:
            status = "离线"
        lines = [
            f"{item.get('zoneName') or ''} · {item.get('serverName') or ''} · {item.get('roleName') or name}",
            f"门派体型：{item.get('forceName') or ''} · {item.get('bodyName') or ''}",
            f"所属阵营：{item.get('campName') or ''}",
            f"所在帮会：{item.get('tongName') or ''}",
            f"登录状态：{status}",
            f"角色标识：{item.get('roleId') or ''}",
        ]
        return_data["data"] = "\n".join(lines)
        return_data["code"] = 200
        return return_data

    async def zhenyan(self, name: str) -> Dict[str, Any]:
        """阵眼"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            items = data.get("data", [])
            if not isinstance(items, list) or not items:
                return_data["msg"] = "未查询到该心法阵眼信息"
                return return_data

            result_msg = f"{name}-{data.get('skillName', '')}\n"
            for item in items:
                if not isinstance(item, dict):
                    continue
                result_msg += f"{item.get('name', '')}：{item.get('desc', '')}\n"

            return_data["data"] = result_msg.rstrip()

        return await self._request_api(
            path="/school/matrix",
            params= {"kungfu": name, "token": self.token},
            processor=processor,
            template=""
        ) 


    async def zilipaixing(self,server: str, school: str) -> Dict[str, Any]:
        """资历排行"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = {
                "items": data,
                "school": school,
                "server": server,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

        return await self._request_api(
            path="/school/seniority",
            params= {"server": server,"school": school,"ticket": self.ticket,"token": self.token,},
            processor=processor,
            template="zilipaixing.html"
        ) 


    async def jineng(self, name: str,update:int) -> Dict[str, Any]:
        """技能"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            groups = []
            for group in data:
                if not isinstance(group, dict):
                    continue

                skills = group.get("data", [])
                if not isinstance(skills, list) or not skills:
                    continue

                parsed_skills = []
                for skill in skills:
                    if not isinstance(skill, dict):
                        continue

                    parsed_skills.append({
                        "name": skill.get("name", ""),
                        "icon": skill.get("icon", ""),
                        "desc": self._clean_newlines(skill.get("desc", "")),
                        "interval": skill.get("interval", ""),
                        "distance": skill.get("distance", ""),
                        "release_type": skill.get("releaseType", ""),
                        "weapon": skill.get("weapon", ""),
                    })

                if parsed_skills:
                    groups.append({
                        "title": group.get("class", "其他技能"),
                        "skills": parsed_skills,
                    })

            if not groups:
                return_data["msg"] = "未查询到该心法技能信息"
                return return_data

            return_data["data"] = {
                "name": name,
                "groups": groups,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

        return await self._request_api(
            path="/school/skills",
            params= {"kungfu": name, "token": self.token},
            processor=processor,
            template="jineng.html"
        ) 


    async def qixue(self, name: str, update:int) -> Dict[str, Any]:
        """奇穴"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            level_titles = {
                1: "主奇穴",
                2: "第一重",
                3: "第二重",
                4: "第三重",
                5: "第四重",
                6: "第五重",
                7: "第六重",
                8: "混池",
            }

            groups = []
            for group in data:
                if not isinstance(group, dict):
                    continue

                level = group.get("level")
                try:
                    level_key = int(level)
                except (TypeError, ValueError):
                    level_key = 0

                items = group.get("data", [])
                if not isinstance(items, list) or not items:
                    continue

                parsed_items = []
                for item in items:
                    if not isinstance(item, dict):
                        continue

                    class_value = item.get("class")
                    is_active = class_value == 1 or str(class_value) == "1"
                    parsed_items.append({
                        "name": item.get("name", ""),
                        "icon": item.get("icon", ""),
                        "desc": self._clean_newlines(item.get("desc", "")),
                        "class_text": "主动" if is_active else "被动",
                        "interval": item.get("interval", "") if is_active else "",
                    })

                if parsed_items:
                    groups.append({
                        "level": level_key,
                        "title": level_titles.get(level_key, f"第{level_key}组"),
                        "talents": parsed_items,
                    })

            if not groups:
                return_data["msg"] = "未查询到该心法奇穴信息"
                return return_data

            groups.sort(key=lambda item: item["level"])
            return_data["data"] = {
                "name": name,
                "groups": groups,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

        return await self._request_api(
            path="/school/talent",
            params= {"kungfu": name, "token": self.token},
            processor=processor,
            template="qixue.html"
        ) 


    async def juesheliaotian(self, server:str, name: str, limit:int, page:int) -> Dict[str, Any]:
        """角色聊天"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            chat_list = data.get("list", [])

            for item in chat_list:
                item["time"] = format_time(item.get("time", 0))

            return_data["data"] = data
            return_data["data"]["server"] = server
            return_data["data"]["roleName"] = name

        return await self._request_api(
            path="/chat/records",
            params= {"server": server,"name": name, "limit": limit, "page": page, "token": self.token},
            processor=processor,
            template="juesheliaotian.html"
        ) 


    async def tongzhanyy(self, server: str) -> Dict[str, Any]:
        """统战歪歪"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            lines = ["【统战歪歪】"]
            for group in (data if isinstance(data, list) else [data]):
                if not isinstance(group, dict):
                    continue
                group_server = group.get("server", "")
                channels = group.get("data", [])
                if not isinstance(channels, list):
                    channels = [channels]

                if len(lines) > 1:
                    lines.append("")
                lines.append(f"服务器：{group_server}")

                for item in channels:
                    if not isinstance(item, dict):
                        continue

                    short_id = item.get("esid") or item.get("asid", "")
                    lines.extend([
                        f"阵营：{item.get('campName', '')}",
                        f"频道ID：{item.get('sid', '')}",
                        f"短位ID：{short_id}",
                        f"在线人数：{item.get('users', '')}",
                        f"频道名：{item.get('snick', '')}",
                        "",
                    ])

                    return_data["data"] = "\n".join(lines)

        return await self._request_api(
            path="/voice/channels",
            params= {"server": server},
            processor=processor,
            template=""
        ) 


    async def xiaoyao(self, name:str) -> Dict[str, Any]:
        """小吃小药"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            result = {}
            query_name = name

            for item in data:
                k = item["kungfu"]
                color = item["color"]
                cls = item["class"]
                item_name = item["name"]

                if k not in result:
                    result[k] = {
                        "kungfu": k,
                        "school": item.get("school") or item.get("kungfu") or "",
                        "purple": {},
                        "blue": {}
                    }

                cell_value = {
                    "name": item_name,
                    "boost": str(item.get("boost") or "").strip(),
                }
                if color == "紫":
                    result[k]["purple"][cls] = cell_value
                else:
                    result[k]["blue"][cls] = cell_value

            return_data["data"]["items"] = list(result.values())
            return_data["data"]["xiaoyao_name"] = query_name
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        return await self._request_api(
            path="/food/list",
            params= {"name": name},
            processor=processor,
            template="xiaoyao.html"
        ) 


    async def huajia(self,server: str, name: str, map: str) -> Dict[str, Any]:
        """家园鲜花"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"]["data"] = data
            return_data["data"]["server"] = server
            return_data["data"]["flower_name"] = name
            return_data["data"]["map_name"] = map
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        return await self._request_api(
            path="/home/flower",
            params= {"server": server, "name": name,  "map": map},
            processor=processor,
            template="huajia.html"
        ) 




 

    async def shitu(self, label: int, server: str, keyword: str, limit:int) -> Dict[str, Any]:
        """师徒招募"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            items = data
            if not items:
                return_data["msg"] = "未查询到师徒招募信息"
                return return_data

            title = "收徒信息" if label == 1 else "拜师信息"
            return_data["data"] = {
                "items": items,
                "server": server,
                "keyword": keyword,
                "type_value": label,
                "title": title,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

        return await self._request_api(
            path="/mentor/search",
            params= {"label": label, "server": server, "keyword": keyword, "limit": limit, "token": self.token},
            processor=processor,
            template="shitu.html"
        ) 


    async def weihu(self, limit:int) -> Dict[str, Any]:
        """维护公告"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            result = data[0]
            return_data["status"] = result.get('id')

            result_msg = "维护推送\n"
            # 仅展示前1条，避免消息过长
            for i, item in enumerate(data[:limit], 1): 
                result_msg += f"{i}. 【{item.get('type', '无类型')}】\n"
                result_msg += f"标题：{item.get('title')}\n"
                result_msg += f"时间：{item.get('date')}\n"
                result_msg += f"链接：{item.get('url', '无链接')}\n"
                
            return_data["data"] = result_msg

        return await self._request_api(
            path="/news/announce",
            params= {"limit": limit},
            processor=processor,
            template=""
        ) 


    async def xinwen(self, limit:int) -> Dict[str, Any]:
        """新闻资讯"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            result = data[0]
            return_data["status"] = int(result.get('catid'))

            result_msg = "新闻资讯推送\n"
            # 仅展示前1条，避免消息过长
            for i, item in enumerate(data[:limit], 1): 
                result_msg += f"{i}. 【{item.get('type', '无类型')}】\n"
                result_msg += f"标题：{item.get('title')}\n"
                result_msg += f"时间：{item.get('date')}\n"
                result_msg += f"链接：{item.get('url', '无链接')}\n"
                
            return_data["data"] = result_msg

        return await self._request_api(
            path="/news/records",
            params= {"limit": limit},
            processor=processor,
            template=""
        ) 


    async def tuanduizhaomu(self, server: str, label:int, keyword: str, limit:int) -> Dict[str, Any]:
        """团队招募"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            recruit_type = {1: "招募", 2: "团长", 3: "团牌"}.get(label, "招募")
            for item in data:
                item["createTime"] = format_time(item["createTime"])   
                item["maxMemberCount"] = f"{item['currentMemberCount']}/{item['maxMemberCount']}"
                return_data["data"]["list"] = data
            return_data["data"]["server"] = server
            return_data["data"]["recruit_type"] = recruit_type
            return_data["data"]["keyword"] = keyword
            return_data["data"]["update_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        return await self._request_api(
            path="/recruit/search",
            params= {"server": server, "label": label, "keyword": keyword, "limit": limit, "token": self.token},
            processor=processor,
            template="tuanduizhaomu.html"
        ) 


    async def daanzhishu(self) -> Dict[str, Any]:
        """答案之书"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = (
                f"答案：{data.get('answer', '')}\n"
                f"鼓励：{data.get('hearten', '')}\n"
            )

        return await self._request_api(
            path="/choice/answer",
            params= {},
            processor=processor,
            template=""
        ) 


    async def tiangou(self) -> Dict[str, Any]:
        """舔狗日志"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = data.get('text')

        return await self._request_api(
            path="/saohua/content",
            params= {},
            processor=processor,
            template=""
        ) 


    async def heshengme(self) -> Dict[str, Any]:
        """喝什么"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            items = data or []
            lines = [
                f"{i}. {str(item).replace('-', ' · ')}"
                for i, item in enumerate(items, 1)
            ]
            return_data["data"] = "\n".join(lines)

        return await self._request_api(
            path="/choice/drink",
            params= {},
            processor=processor,
            template=""
        ) 


    async def chishengme(self) -> Dict[str, Any]:
        """吃什么"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            items = data or []
            lines = [f"{i}. {item}" for i, item in enumerate(items, 1)]
            return_data["data"] = "\n".join(lines)

        return await self._request_api(
            path="/choice/food",
            params= {},
            processor=processor,
            template=""
        ) 


    async def shaohua(self) -> Dict[str, Any]:
        """随机骚话"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = data.get('text')

        return await self._request_api(
            path="/saohua/random",
            params= {},
            processor=processor,
            template=""
        ) 


    async def zhananyulu(self) -> Dict[str, Any]:
        """渣男语录"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            return_data["data"] = data.get('text')

        return await self._request_api(
            path="/saohua/zhanan",
            params= {},
            processor=processor,
            template=""
        ) 


    async def keju(self,subject: str, limit: int) -> Dict[str, Any]:
        """科举"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            result_msg = ""
            for m in data:
                result_msg += f"{m['id']}.{m['question']}\n"
                result_msg += f"答案：{m['answer']}\n\n"

            return_data["data"] = result_msg

        return await self._request_api(
            path="/exam/search",
            params= {"subject": subject, "limit": limit},
            processor=processor,
            template=""
        ) 


    async def kaifu(self, server: str) -> Dict[str, Any]:
        """开服状态查询"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            list_data = data[0]
            status = list_data.get("status")
            
            opened = str(status) in {"1", "True", "true", "已开服"} or status == 1
            status_bool = bool(opened)
            zone = list_data.get("zone") or ""
            if zone.endswith("大区"):
                zone_label = zone
            elif zone.endswith("区"):
                zone_label = zone[:-1] + "大区"
            elif zone:
                zone_label = f"{zone}大区"
            else:
                zone_label = ""
            state = "已开服" if opened else "维护中"
            version = list_data.get("version") or list_data.get("now_version") or ""
            maintain = format_time(list_data.get("maintainTime") or list_data.get("maintain") or list_data.get("time"))
            opened_at = format_time(list_data.get("openTime") or list_data.get("lastOpen") or "")
            if maintain:
                maintain = datetime.strptime(maintain, "%Y-%m-%d %H:%M:%S").strftime("%m月%d日 %H:%M:%S") if len(maintain) >= 19 else maintain
            if opened_at:
                opened_at = datetime.strptime(opened_at, "%Y-%m-%d %H:%M:%S").strftime("%m月%d日 %H:%M:%S") if len(opened_at) >= 19 else opened_at
            return_data["status"] = status_bool
            lines = [f"{zone_label + '：' if zone_label else ''}{server} 「 {state} 」"]
            for label, value in (("最新版本", version), ("维护时间", maintain), ("上次开服", opened_at)):
                if value:
                    lines.append(f"{label}：{value}")
            return_data["data"] = "\n".join(lines)

        return await self._request_api(
            path="/server/status/check",
            params= {"server": server, "type": 1},
            processor=processor,
            template=""
        ) 


    async def jigai(self) -> Dict[str, Any]:
        """技改记录"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            result_msg = "最近技改\n"
            
            for i, item in enumerate(data[:3], 1): 
                result_msg += f"{i}. {item.get('title')}\n"
                result_msg += f"时间：{item.get('time')}\n"
                result_msg += f"链接：{item.get('url', '无链接')}\n\n"
                
            return_data["data"] = result_msg

        return await self._request_api(
            path="/skill/rework",
            params= {},
            processor=processor,
            template=""
        ) 


    async def diaoluo(self, name: str, server: str, limit: int ) -> Dict[str, Any]:
        """物品掉落记录"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:   
            for item in data:
                item["time"] = format_time(item.get("time"))

            return_data["data"] = {
                "items": data,
                "name": name,
                "limit": limit,
                "server": server,
                "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

        return await self._request_api(
            path="/reward/statistics",
            params= {"server": server, "name": name, "limit": limit, "token": self.token},
            processor=processor,
            template="diaoluo.html"
        ) 




    async def kuafumingjian(self, server: str = "", mode: str = "33") -> Dict[str, Any]:
        """跨服名剑"""
        mode_code = self._arena_mode_code(mode)
        mode_name = {0: "2v2", 1: "3v3", 2: "5v5"}.get(mode_code, "3v3")

        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = self._rank_items(data)
            rows = []
            for index, item in enumerate(items, 1):
                wins = int(item.get("seasonWinCount") or 0)
                total = int(item.get("seasonTotalCount") or 0)
                win_rate = f"{wins * 100 // total}%" if total else "-"
                rows.append([
                    str(index),
                    self._pick(item, "corpsName", "name", "roleName"),
                    self._pick(item, "corpsLevel", "level"),
                    str(total),
                    win_rate,
                ])
            title = f"跨服名剑 {mode_name}"
            subtitle = f"{server or '全服'} · 更新时间：{self._now_text()}"
            self._set_table(return_data, title, ["排名", "战队", "战队等级", "总场次", "胜率"], rows, subtitle, "暂无排行数据")
            if return_data.get("data"):
                return_data["data"]["server"] = server
                return_data["data"]["rank_name"] = "跨服名剑榜"
                return_data["data"]["mode_label"] = mode_name.upper()
                return_data["data"]["update_time"] = self._now_text()

        params = {"mode": mode_code, "token": self.token}
        if server:
            params["server"] = server
        return await self._request_api("/rank/ladder", params, processor, "data_list.html")

    async def wulinzhengba(self, camp: str = "恶人") -> Dict[str, Any]:
        """武林争霸赛"""
        camp_id = camp_code(camp)
        camp_name = "恶人谷" if camp_id == 2 else "浩气盟"

        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            raw_items = self._rank_items(data, inherit=False)
            items = raw_items[:100]
            rows = []
            for index, item in enumerate(items, 1):
                rows.append([
                    self._pick(item, "rankNum", "rank", default=str(index)),
                    self._pick(item, "tongName", "tong_name", "name"),
                    self._pick(item, "masterName", "master_name"),
                    self._pick(item, "score", "totalScore", "titlePoint", "value"),
                ])
            title = f"武林争霸赛 · {camp_name}"
            subtitle = "全服 · 更新时间：{0}".format(self._now_text())
            self._set_table(return_data, title, ["排名", "帮会", "帮主", "积分"], rows, subtitle, "暂无排行数据")
            if return_data.get("data"):
                if len(raw_items) > 100:
                    return_data["data"]["note"] = "仅展示前 100 名"
                return_data["data"]["camp_name"] = camp_name
                return_data["data"]["camp_class"] = "camp-eren" if camp_id == 2 else "camp-haoqi"
                return_data["data"]["rank_name"] = "武林争霸"
                return_data["data"]["update_time"] = self._now_text()

        params = {"camp": camp_id, "token": self.token}
        return await self._request_api("/rank/contest", params, processor, "data_list.html")

    async def calcd_attribute(self, server: str, name: str) -> Dict[str, Any]:
        """角色属性（已收录的装备与属性面板）"""
        return await self._calcd_render("/calcd/attribute", {"server": server, "name": name})

    async def calcd_equip(self, server: str, name: str, kungfu: str, equip_type: str) -> Dict[str, Any]:
        """装备（指定心法与配装类型的那一套）"""
        kungfu_name = await self._resolve_kungfu(kungfu)
        if not kungfu_name:
            return_data = self._init_return_data()
            return_data["msg"] = f"未找到该心法：{kungfu}。心法可用简称，如鲸鱼、田螺、气纯。"
            return return_data
        type_name = _EQUIP_TYPE_ALIASES.get(str(equip_type or "").strip().casefold())
        if not type_name:
            return_data = self._init_return_data()
            return_data["msg"] = "配装类型填 PVP、PVE、PVX，或竞技对抗、秘境挑战、通用、休闲。"
            return return_data
        result = await self._calcd_render(
            "/calcd/detail",
            {"server": server, "name": name, "kungfu": kungfu_name, "type": type_name},
        )
        if result.get("code") != 200:
            result["msg"] = f"未取到「{kungfu_name} · {type_name}」这套配装：{result.get('msg') or '接口无数据'}"
        return result

    async def _resolve_kungfu(self, name: str) -> str:
        """心法简称转标准全名，复用本地 kungfu 表"""
        text = str(name or "").strip()
        if not text:
            return ""
        row = await self._sql_db.select_one(
            "kungfu",
            "name=? OR name1=? OR name2=? OR name3=? OR name4=? OR name5=?",
            (text, text, text, text, text, text),
        )
        return str((row or {}).get("name") or "").strip()

    async def _calcd_render(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """装备面板渲染，attribute 与 detail 共用"""
        server = str(params.get("server") or "")
        name = str(params.get("name") or "")
        quality_colors = {0: "#9ca3af", 1: "#9ca3af", 2: "#22c55e", 3: "#60a5fa", 4: "#c084fc", 5: "#fb923c"}

        def as_int(value: Any) -> int:
            try:
                return int(str(value).strip())
            except (TypeError, ValueError):
                return 0

        def as_text(value: Any) -> str:
            return "" if value is None else str(value).strip()

        def icon_url(icon_id: Any) -> str:
            text = as_text(icon_id)
            return f"https://icon.jx3box.com/icon/{text}.png" if text.isdigit() else ""

        def attr_rows(pairs: Any) -> list:
            rows = []
            for pair in pairs or []:
                if not isinstance(pair, dict):
                    continue
                label = as_text(pair.get("name")) or as_text(pair.get("typeName"))
                if not label:
                    continue
                rows.append({"label": label, "value": pair.get("value")})
            return rows

        def attr_label(key: Any) -> str:
            text = as_text(key)
            return _ATTRIBUTE_LABELS.get(text, text[2:] if text.startswith("at") else text)

        def magic_rows(items: Any) -> list:
            rows = []
            for magic in items or []:
                if not isinstance(magic, dict):
                    continue
                label = as_text(magic.get("itemName")) or attr_label(magic.get("typeName"))
                if not label:
                    continue
                span = magic.get("itemValue") if isinstance(magic.get("itemValue"), dict) else {}
                low, high = span.get("Param1Min"), span.get("Param1Max")
                rows.append({
                    "label": label,
                    "value": f"{low} - {high}" if low != high else low,
                    "type": attr_label(magic.get("typeName")),
                    "desc": as_text(magic.get("itemDesc")),
                })
            return rows

        def enchant_entry(enchant: Any) -> Dict[str, Any]:
            if not isinstance(enchant, dict) or not enchant:
                return {}
            return {
                "name": as_text(enchant.get("itemName")),
                "effect": as_text(enchant.get("attribute1Name")),
                "score": enchant.get("itemScore"),
                "icon": icon_url(enchant.get("itemId")),
                "target": as_text(enchant.get("destItemSubType")),
            }

        def diamond_entry(diamond: Any) -> Dict[str, Any]:
            if not isinstance(diamond, dict) or not diamond:
                return {}
            attrs = []
            raw = diamond.get("itemAttr") if isinstance(diamond.get("itemAttr"), dict) else {}
            for key, value in raw.items():
                attrs.append({"label": attr_label(key), "value": value})
            return {
                "name": as_text(diamond.get("itemName")),
                "quality": as_int(diamond.get("itemQuality")),
                "score": diamond.get("itemScore"),
                "icon": icon_url(diamond.get("iconId")),
                "attrs": attrs,
            }

        def mount_rows(mounts: Any) -> list:
            merged: Dict[str, Dict[str, Any]] = {}
            for mount in mounts or []:
                if not isinstance(mount, dict):
                    continue
                label = as_text(mount.get("itemName"))
                if not label:
                    continue
                entry = merged.setdefault(label, {
                    "name": label,
                    "quality": as_int(mount.get("itemQuality")),
                    "icon": icon_url(mount.get("iconId")),
                    "count": 0,
                })
                entry["count"] += 1
            return list(merged.values())

        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            if not isinstance(data, dict) or not data:
                return_data["msg"] = "未收录该角色的装备与属性数据"
                return
            equipments = []
            for index, item in enumerate(data.get("equipList") or []):
                if not isinstance(item, dict):
                    continue
                item_name = str(item.get("itemName") or "").strip()
                if not item_name:
                    continue
                quality = as_int(item.get("itemQuality"))
                icon_id = str(item.get("iconId") or "").strip()
                equipments.append({
                    "order": item.get("itemIndex", index),
                    "name": item_name,
                    "icon": icon_url(icon_id),
                    "quality": quality,
                    "color": quality_colors.get(quality, "#9ca3af"),
                    "strength_level": as_int(item.get("strengthLevel")),
                    "max_strength_level": as_int(item.get("maxStrengthLevel")),
                    "level": item.get("itemLevel"),
                    "need_level": item.get("needLevel"),
                    "type": as_text(item.get("itemType")),
                    "kind": as_text(item.get("itemKind")),
                    "source": as_text(item.get("itemSource")),
                    "school_name": as_text(item.get("schoolName")),
                    "school_id": as_text(item.get("itemSchool")),
                    "belong_school": as_text(item.get("belongSchool")),
                    "magic_type": as_text(item.get("magicType")),
                    "set_id": as_text(item.get("setId")),
                    "tab_id": item.get("tabId"),
                    "tab_index": item.get("tabIndex"),
                    "plus": item.get("itemPlus"),
                    "attribs": attr_rows(item.get("itemAttrib")),
                    "magic": magic_rows(item.get("itemMagic")),
                    "enchant": enchant_entry(item.get("minEnchant")),
                    "enchant2": enchant_entry(item.get("maxEnchant")),
                    "diamond": diamond_entry(item.get("colorDiamond")),
                    "mounts": mount_rows(item.get("mountDiamond")),
                    "desc": [as_text(line) for line in (item.get("itemDesc") or []) if as_text(line)],
                })
            qualities = []
            for panel in data.get("panelList") or []:
                if not isinstance(panel, dict):
                    continue
                label = str(panel.get("name") or "").strip()
                if not label:
                    continue
                entry = {"label": label, "value": panel.get("value")}
                if panel.get("percent") not in (None, ""):
                    entry["percent"] = panel.get("percent")
                qualities.append(entry)
            suits = []
            for suit in data.get("suits") or []:
                if not isinstance(suit, dict):
                    continue
                suit_name = str(suit.get("name") or "").strip()
                if not suit_name:
                    continue
                attributes = [
                    {
                        "name": str(attr.get("name") or ""),
                        "pieces": attr.get("pieces"),
                        "value": attr.get("value"),
                    }
                    for attr in (suit.get("attributes") or [])
                    if isinstance(attr, dict)
                ]
                suits.append({"name": suit_name, "count": suit.get("count"), "attributes": attributes})
            show = data.get("showInfo") if isinstance(data.get("showInfo"), dict) else {}
            effects = []
            for effect in data.get("enchantEffects") or []:
                if isinstance(effect, dict):
                    effects.append({
                        "label": as_text(effect.get("name")) or as_text(effect.get("itemName")) or as_text(effect.get("typeName")),
                        "value": effect.get("value"),
                        "desc": as_text(effect.get("desc")),
                    })
                elif as_text(effect):
                    effects.append({"label": as_text(effect), "value": ""})
            return_data["data"] = {
                "roleName": str(data.get("roleName") or name),
                "serverName": str(data.get("serverName") or server),
                "zoneName": str(data.get("zoneName") or ""),
                "forceName": str(data.get("forceName") or ""),
                "kungfuName": str(data.get("kungfuName") or ""),
                "kungfuType": str(data.get("kungfuType") or ""),
                "bodyName": str(data.get("bodyName") or ""),
                "campName": str(data.get("campName") or ""),
                "tongName": str(data.get("tongName") or ""),
                "equipScore": data.get("equipScore"),
                "equipType": str(data.get("equipType") or ""),
                "seasonName": str(data.get("seasonName") or ""),
                "cardUrl": str(show.get("showAvatar") or ""),
                "showHash": as_text(show.get("showHash")),
                "showIndex": show.get("showIndex"),
                "ids": [
                    {"label": "roleId", "value": data.get("roleId")},
                    {"label": "globalId", "value": data.get("globalId")},
                    {"label": "forceId", "value": data.get("forceId")},
                    {"label": "kungfuId", "value": data.get("kungfuId")},
                    {"label": "bodyId", "value": data.get("bodyId")},
                    {"label": "campId", "value": data.get("campId")},
                ],
                "effects": effects,
                "qualities": qualities,
                "equipments": equipments,
                "suits": suits,
                "updateTime": self._chinese_date(data.get("cacheTime")) if data.get("cacheTime") else self._now_text(),
                "cacheTime": data.get("cacheTime"),
            }

        params["token"] = self.token
        return await self._request_api(
            path,
            params,
            processor,
            "standalone/shuxing.html",
        )

    async def bukuai(self, server: str = "") -> Dict[str, Any]:
        """捕快荣誉"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = self._rank_items(data)
            rows = []
            for index, item in enumerate(items, 1):
                rows.append([
                    self._pick(item, "rankNum", "rank", default=str(index)),
                    self._pick(item, "roleName", "name", "role_name"),
                    self._pick(item, "forceName", "force"),
                    self._pick(item, "serverName", "server"),
                    self._pick(item, "score", "totalScore", "value", "bounty"),
                ])
            subtitle = f"{server or '全服'} · 更新时间：{self._now_text()}"
            self._set_table(return_data, "捕快荣誉", ["排名", "角色", "门派", "区服", "积分"], rows, subtitle, "暂无排行数据")
            if return_data.get("data"):
                return_data["data"]["server"] = server
                return_data["data"]["rank_name"] = "捕快荣誉榜"
                return_data["data"]["update_time"] = self._now_text()

        params = {"name": "捕快荣誉榜", "token": self.token}
        if server:
            params["server"] = server
        return await self._request_api("/rank/jianghu", params, processor, "data_list.html")

    async def langke(self, server: str = "") -> Dict[str, Any]:
        """江湖浪客"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = self._rank_items(data)
            rows = []
            for index, item in enumerate(items, 1):
                rows.append([
                    self._pick(item, "rankNum", "rank", default=str(index)),
                    self._pick(item, "roleName", "name", "role_name"),
                    self._pick(item, "serverName", "server", default=server or "全服"),
                    self._pick(item, "score", "totalScore", "value", "bounty"),
                ])
            subtitle = f"{server or '全服'} · 更新时间：{self._now_text()}"
            self._set_table(return_data, "江湖浪客", ["排名", "角色", "区服", "积分"], rows, subtitle, "暂无排行数据")
            if return_data.get("data"):
                return_data["data"]["server"] = server
                return_data["data"]["rank_name"] = "江湖浪客榜"
                return_data["data"]["update_time"] = self._now_text()

        params = {"name": "江湖浪客榜", "token": self.token}
        if server:
            params["server"] = server
        return await self._request_api("/rank/jianghu", params, processor, "data_list.html")

    async def juedou(self, server: str = "", mode: str = "公开") -> Dict[str, Any]:
        """决斗挑战"""
        mode_code = self._wanted_mode(mode)
        mode_name = "私密" if mode_code == 2 else "公开"

        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = self._rank_items(data)
            rows = []
            for index, item in enumerate(items, 1):
                rows.append([
                    self._pick(item, "rankNum", "rank", default=str(index)),
                    self._pick(item, "roleName", "name", "role_name"),
                    self._pick(item, "serverName", "server", default=server or "全服"),
                    self._pick(item, "money", "score", "totalScore", "value", "bounty"),
                ])
            title = f"决斗挑战 {mode_name}"
            subtitle = f"{server or '全服'} · 更新时间：{self._now_text()}"
            self._set_table(return_data, title, ["排名", "角色", "区服", "赏金"], rows, subtitle, "暂无排行数据")
            if return_data.get("data"):
                return_data["data"]["server"] = server
                return_data["data"]["rank_name"] = "决斗挑战榜"
                return_data["data"]["update_time"] = self._now_text()

        params = {"mode": mode_code, "token": self.token}
        if server:
            params["server"] = server
        return await self._request_api("/rank/wanted", params, processor, "data_list.html")

    async def zilifenbu(self, server: str, name: str, class_id: str = "1", subclass: str = "") -> Dict[str, Any]:
        """资历分布"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            payload = data if isinstance(data, dict) else {}
            tree = payload.get("data") if isinstance(payload.get("data"), dict) else payload
            tree = tree.get("total", tree) if isinstance(tree, dict) else tree
            groups: list[dict[str, Any]] = []
            group_map: dict[str, int] = {}

            def add_item(category: str, sub_name: str, done: int, total: int) -> None:
                percent = done * 100 // total if total else 0
                if percent >= 95:
                    bar_class = "bar-full"
                elif percent >= 70:
                    bar_class = "bar-high"
                elif percent >= 40:
                    bar_class = "bar-mid"
                elif percent >= 15:
                    bar_class = "bar-low"
                else:
                    bar_class = "bar-min"
                if category not in group_map:
                    group_map[category] = len(groups)
                    groups.append({
                        "name": category,
                        "color_class": f"zl-cat-{len(groups) % 6}",
                        "items": [],
                    })
                groups[group_map[category]]["items"].append({
                    "sub_name": sub_name,
                    "done": str(done),
                    "total": str(total),
                    "percent": percent,
                    "percent_text": f"{percent}%",
                    "bar_class": bar_class,
                    "bar_style": self._bar_style(bar_class),
                })

            def walk(node, prefix: str) -> None:
                if not isinstance(node, dict):
                    return
                for key, value in node.items():
                    if not isinstance(value, dict):
                        continue
                    pieces = value.get("pieces")
                    seniority = value.get("seniority")
                    if isinstance(pieces, dict) and isinstance(seniority, dict):
                        done = int(pieces.get("speed") or 0)
                        total = int(pieces.get("total") or 0)
                        category = prefix.rstrip(" / ") or key
                        add_item(category, key, done, total)
                    else:
                        walk(value, f"{prefix}{key} / ")

            walk(tree, "")
            if not groups:
                return_data["msg"] = "暂无资历分布数据"
                return
            role = name
            return_data["data"] = {
                "groups": groups,
                "server": server,
                "role_name": role,
                "update_time": self._now_text(),
                "disable_row_limit": True,
                "title": f"{role} 资历分布",
                "subtitle": f"{server} · 更新时间：{self._now_text()}",
            }

        params = {"server": server, "name": name, "class": class_id, "token": self.token}
        if subclass:
            params["subclass"] = subclass
        return await self._request_api("/role/achievement", params, processor, "data_list.html")

    async def waiguansousuo(self, name: str) -> Dict[str, Any]:
        """外观搜索"""
        async def processor(data: Any, return_data: Dict[str, Any]) -> None:
            items = self._as_list(data)
            rows = []
            for item in items:
                rows.append([
                    self._pick(item, "name"),
                    self._pick(item, "alias", "wblalias"),
                    self._pick(item, "class", "subclass"),
                    self._pick(item, "value"),
                    self._pick(item, "date"),
                ])
            subtitle = f"关键词：{name} · 更新时间：{self._now_text()}"
            self._set_table(return_data, "外观搜索", ["名称", "别名", "分类", "参考价", "时间"], rows, subtitle, "暂无外观搜索结果")
            if return_data.get("data"):
                return_data["data"]["rank_name"] = "外观搜索"
                return_data["data"]["search_name"] = name
                return_data["data"]["update_time"] = self._now_text()

        return await self._request_api("/trade/item/search", {"name": name, "token": self.token}, processor, "data_list.html")

    async def token_stats(self, token: str, kind: str = "token") -> dict:
        """校验令牌可用性。GET /token/stats

        /active/calendar 是公开接口，不带令牌也返回 200 且没有令牌字段，
        用它探测会把任何字符串都判成有效，失效池巡检因此会把坏令牌全部恢复。
        """
        result = self._init_return_data()
        token = (token or "").strip()
        if not token:
            result["msg"] = "未提供令牌"
            result["valid"] = False
            return result
        if kind == "push_token":
            # 推送令牌只能由推送连接结果判定，业务接口探测会把它误判成失效
            result["msg"] = "推送令牌无法通过业务接口校验，以推送连接结果为准。"
            result["_transport_error"] = True
            return result
        data = await self._api.get(self.base_url + "/token/stats", params={"token": token}, out_key=None)
        if data is None:
            result["msg"] = "令牌状态查询失败"
            result["valid"] = False
            result["_transport_error"] = True
            return result
        if isinstance(data, dict) and data.get("_error"):
            result["msg"] = self._token_error_message(data["_error"], kind)
            result["valid"] = False
            result["_code"] = data.get("_code")
            return result
        payload = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else {}
        if not payload:
            # 端点正常应答但读不到任何令牌字段：按查询失败处理，绝不默认有效
            result["msg"] = "令牌状态查询失败：接口未返回令牌信息"
            result["valid"] = False
            result["_transport_error"] = True
            return result
        level = payload.get("level")
        used = payload.get("used")
        remaining = payload.get("remaining")
        expire_at = payload.get("expireAt")
        valid = payload.get("valid")
        result["valid"] = True if valid is None else bool(valid)
        if valid is False:
            from .credentials import credential_label

            result["msg"] = f"JX3API {credential_label(kind)}已失效，请更换后再试。"
            return result
        lines = ["JX3API 令牌状态", "状态：有效"]
        if level is not None:
            lines.append(f"等级：LV.{level}")
        if used is not None:
            lines.append(f"已用：{used} 次")
        if str(level) == "2" or remaining is not None:
            if remaining is not None:
                lines.append(f"剩余：{remaining} 次")
        if expire_at:
            from datetime import datetime
            try:
                ts = int(expire_at)
                if ts > 10_000_000_000:
                    ts //= 1000
                lines.append("到期：" + datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"))
            except Exception:
                lines.append(f"到期：{expire_at}")
        elif str(level) == "1":
            lines.append("到期：永久")
        result["code"] = 200
        result["data"] = "\n".join(lines)
        result["detail"] = payload
        return result

    async def view_managers(self, display_name: str, rows: list[dict]) -> Dict[str, Any]:
        """授权管理图片。"""
        return_data = self._init_return_data()
        try:
            return_data["temp"] = await load_template("data_list.html")
        except FileNotFoundError:
            logger.error("加载授权管理模板失败")
            return_data["msg"] = "系统错误：模板文件不存在"
            return return_data
        if not rows:
            return_data["msg"] = "当前没有已授权的插件管理员。"
            return return_data
        table_rows = [
            [
                f"{item.get('rank') or index}.",
                str(item.get("role") or "管理员"),
                str(item.get("name") or "未设置昵称"),
                str(item.get("identity") or "未获取到身份信息"),
            ]
            for index, item in enumerate(rows, 1)
        ]
        return_data["data"] = self._table_data(
            "授权管理",
            ["序号", "身份", "昵称", "身份信息"],
            table_rows,
            subtitle=display_name or "插件管理员",
            note="认领人不可被删除；授权管理员可管理通知开关与查询接口令牌。",
        )
        return_data["data"]["display_name"] = display_name or "插件管理员"
        return_data["data"]["update_time"] = self._now_text()
        return_data["data"]["disable_row_limit"] = True
        return_data["data"]["page_meta"] = " · ".join(part for part in (
            "授权管理",
            str(return_data["data"].get("display_name") or "").strip(),
            str(return_data["data"].get("update_time") or "").strip(),
        ) if str(part or "").strip())
        return_data["code"] = 200
        return return_data

    async def validate_ticket_ex(self, ticket: str, token: str = "") -> tuple[bool, str, bool]:
        """Validate one ticket and mark network failures as retryable."""
        ticket = (ticket or "").strip()
        if not ticket:
            return False, "未提供推栏标识。", False
        if "," in ticket or "，" in ticket:
            return False, "推栏标识需要逐个校验。", False
        token = (token or "").strip()
        if not token:
            return False, "校验推栏标识需要可用的 JX3API Token。", False
        data = await self._base_request(
            "/school/seniority",
            {"ticket": ticket, "token": token},
        )
        if data is None:
            return False, "推栏标识校验请求失败，请稍后重试。", True
        if isinstance(data, dict) and data.get("_error"):
            error = str(data["_error"])
            token_error = credential_failure(error, data.get("_code"))
            if token_error:
                return False, "推栏标识校验未完成：校验用接口令牌不可用。", False
            return False, "推栏标识校验失败，可能是标识已过期或无效。", False
        return True, "推栏标识校验通过", False
