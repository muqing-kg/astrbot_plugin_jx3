import inspect
import time
from pathlib import Path
from typing import cast

from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register, StarTools
from astrbot.api import AstrBotConfig

from .core.plugin_log import logger

from .core.sqlite import AsyncSQLiteDB
from .core.group_info import ensure_group_display_name
from .core.jx3api_data import JX3APIService
from .core.jx3box_data import JX3BOXService
from .core.async_task import AsyncTask
from .core.message import MessageBuilder
from .core.decorations import set_bot_name
from .core.fun_basic import load_as_base64
from .core.session_store import SessionStore
from .core.session_policy import (
    GROUP_SECRET_FORBIDDEN,
    NEED_TICKET,
    NEED_TOKEN,
    PRIVATE_ONLY_COMMAND_IDS,
    UNBOUND_SERVER,
    UNKNOWN_SERVER,
    inject_optional_server_args,
    is_group_umo,
    CLAIM_PHRASE,
    resolve_display_name,
    valid_display_name,
    hint_authorize_usage,
    hint_bind_ok,
    hint_claim_ok,
    hint_claim_phrase,
    hint_deauthorize_usage,
    hint_group_only_manage,
    hint_group_secret,
    hint_list_admins_empty,
    hint_need_claim,
    hint_private_only_claim,
    hint_need_ticket,
    hint_need_token,
    hint_need_push_token,
    hint_push_need_bind,
    hint_push_ok,
    hint_secret_saved,
    hint_umo_invalid,
    hint_unbound,
    hint_command_usage,
    inject_server_args,
    parse_admin_command,
    remap_admin_parts,
    current_command_name,
    format_command_error,
    hint_unknown_server,
    can_bind_session,
    is_astrbot_admin,
    normalize_system_prefixes,
    match_system_prefix,
    strip_command_prefix,
)
from .core.credential_runtime import execute_query_with_credentials
from .core.credentials import reset_request_credentials, set_request_credentials
from .core.mentions import mentioned_bot, mentioned_target, message_text_without_bot_mentions
from .core.page_api import SessionPageAPI
from .core.event_catalog import FREE_PUSH_ACTIONS, push_arg_map
from .core.command_catalog import apply_command_overrides, resolve_command, suggest_command
from .core.rank_catalog import match_rank_name
from .core.server_catalog import apply_alias_overrides, canonical_server
from .core.plugin_settings import PluginSettings


@register("astrbot_plugin_jx3",
          "muqing-kg",
          "聚合剑网三游戏数据，提供查询、图片渲染和后台推送。",
          "3.5.0",
          "https://github.com/muqing-kg/astrbot_plugin_jx3"
)
class Jx3ApiPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.conf = config
        self.prefix = self.conf.get("prefix", {}) or {}
        self.system_prefixes = self._load_system_prefixes()
        if self.prefix.get("enable"):
            logger.info(f"已启用指令前缀功能，前缀为：{self.prefix.get('text')}")
        else:
            logger.info("未启用插件指令前缀，走 AstrBot 默认前缀。")

        self.get_data_path()
        self.load_local_base64()
        self.create_all()
        self.command_map = {}
        self._credential_cursors: dict[str, int] = {}
        logger.info("jx3api插件初始化完成")

    async def initialize(self):
        try:
            await self.local_sql_db.connect()
            await self.plugin_sql_db.connect()
            await self.init_achievement_cache_data()
            await self.sessions.init()
            await self.sessions.migrate_global_credentials(
                self._global_token(),
                self._global_push_token(),
                self._global_ticket(),
            )
            if self._global_token() or self._global_push_token() or self._global_ticket():
                self.conf["jx3api_token"] = ""
                self.conf["jx3api_push_token"] = ""
                self.conf["jx3api_ws_token"] = ""
                self.conf["jx3api_ticket"] = ""
                save = getattr(self.conf, "save_config_async", None)
                if callable(save):
                    await save()
            await self.sessions.mark_astrbot_admin_claims(self._astrbot_admin_ids())
            await self.jx3api.check_credential_pool_status(self.sessions)
            await self.settings.init()
            global_config = await self.settings.global_config(self.conf)
            self.conf["jx3api_base_url"] = str(global_config["jx3api_base_url"])
            self.conf["jx3api_ws_url"] = str(global_config["jx3api_ws_url"])
            self.conf["jx3api_ssl_verify"] = bool(global_config["jx3api_ssl_verify"])
            set_bot_name(str(global_config["bot_name"]))
            self.prefix = {
                "enable": bool(global_config["prefix_enable"]),
                "text": str(global_config["prefix_text"]),
            }
            self.jx3api._api.ssl_verify = bool(global_config["jx3api_ssl_verify"])
            self.jx3box._api.ssl_verify = bool(global_config["jx3api_ssl_verify"])
            self.command_catalog = apply_command_overrides(
                await self.settings.command_overrides(),
                await self.settings.command_aliases(),
            )
            self.server_catalog = apply_alias_overrides(await self.settings.server_aliases())
            self.push_name_overrides = await self.settings.push_name_overrides()
            self.jx3api.push_names = dict(self.push_name_overrides)
            self.jx3api.command_catalog = self.command_catalog
            await self.jx3at.init_tasks()
            try:
                SessionPageAPI(self).register()
            except Exception as e:
                logger.warning(f"插件页面注册失败（不影响核心功能）: {e}")
        except Exception:
            if self.jx3at is not None:
                await self.jx3at.destroy()
            logger.exception("功能模块初始化失败")
            raise
        self.ini_command_map()
        logger.info("jx3api 异步插件初始化完成")

    async def terminate(self):
        for closer in (
            self.jx3at.destroy if self.jx3at else None,
            self.jx3api.close if self.jx3api else None,
            self.jx3box.close if self.jx3box else None,
            self.local_sql_db.close if self.local_sql_db else None,
            self.plugin_sql_db.close if self.plugin_sql_db else None,
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception:
                logger.exception("插件资源释放失败")
        logger.info("jx3api插件已卸载/停用")

    def get_data_path(self):
        self.local_data_dir = StarTools.get_data_dir("astrbot_plugin_jx3")
        self.plugin_data_dir = Path(__file__).parent / "data"
        self.plugin_temp_dir = Path(__file__).parent / "templates"
        self.local_data_path = self.local_data_dir / "local_data.db"
        self.plugin_data_path = self.plugin_data_dir / "plugin_data.db"
        self.plugin_temp_img = self.plugin_temp_dir / "img"
        self.plugin_temp_sect = self.plugin_temp_dir / "img" / "sect"
        self.plugin_temp_serendipity = self.plugin_temp_dir / "img" / "serendipity"

    def load_local_base64(self):
        self.icons = {
            "img": load_as_base64(str(self.plugin_temp_img)),
            "sect": load_as_base64(str(self.plugin_temp_sect)),
            "serendipity": load_as_base64(str(self.plugin_temp_serendipity)),
        }
        neutral = self.icons["img"].get("中立")
        if neutral:
            self.icons["sect"].setdefault("大侠", neutral)
            self.icons["sect"].setdefault("中立", neutral)

    def create_all(self):
        self.local_sql_db = AsyncSQLiteDB(str(self.local_data_path))
        self.plugin_sql_db = AsyncSQLiteDB(str(self.plugin_data_path))
        self.sessions = SessionStore(self.local_sql_db)
        self.jx3api = JX3APIService(self.conf, self.plugin_sql_db, self.local_sql_db)
        self.jx3box = JX3BOXService(self.conf, self.plugin_sql_db, self.local_sql_db)
        self.jx3at = AsyncTask(
            cast(Context, self.context),
            self.conf,
            self.jx3api,
            self.jx3box,
            self.sessions,
        )
        self.jx3cmd = MessageBuilder(
            "",
            self.jx3api,
            self.jx3box,
            self.jx3at,
            self.icons,
        )
        self.settings = PluginSettings(self.local_sql_db)
        self.command_catalog = apply_command_overrides({})
        self.server_catalog = apply_alias_overrides({})
        self.sessions.resolve_server = lambda name: canonical_server(self.server_catalog, name)

    async def init_achievement_cache_data(self):
        await self.local_sql_db.execute("""
        CREATE TABLE IF NOT EXISTS achievement_cache(
            key TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)

    def ini_command_map(self):
        self.command_map = {
            "功能": self.jx3cmd.helps,
            "通知管理": self.jx3cmd.notice_manage,
            "日常": self.jx3cmd.richang,
            "日常预测": self.jx3cmd.richangyuche,
            "穹野卫": self.jx3cmd.qiongyewei,
            "披风会": self.jx3cmd.pifenghui,
            "云从社": self.jx3cmd.yunchongshe,
            "楚天社": self.jx3cmd.chutianshe,
            "赤兔": self.jx3cmd.benrichitu,
            "本周赤兔": self.jx3cmd.benzhouchitu,
            "烟花": self.jx3cmd.yanhuachaxun,
            "刷马": self.jx3cmd.shuma,
            "马场": self.jx3cmd.machang,
            "战绩": self.jx3cmd.zhanji,
            "名剑排行": self.jx3cmd.mingjianpaihang,
            "名剑统计": self.jx3cmd.mingjiantongji,
            "名士排行": self.jx3cmd.mingshiwushiqiang,
            "江湖排行": self.jx3cmd.laojianghuwushiqiang,
            "兵甲排行": self.jx3cmd.bingjiacangjiawushiqiang,
            "名师排行": self.jx3cmd.mingshiwushiqiang_mentor,
            "薪火排行": self.jx3cmd.xinhuoxiangchuanwushiqiang,
            "家园排行": self.jx3cmd.luyuanguangjiyibaiqiang,
            "本周恶人战功榜": self.jx3cmd.benzhouerenwushiqiang,
            "本周浩气战功榜": self.jx3cmd.benzhouhaoqiwushiqiang,
            "上周恶人战功榜": self.jx3cmd.shangzhouerenwushiqiang,
            "上周浩气战功榜": self.jx3cmd.shangzhouhaoqiwushiqiang,
            "赛季恶人战功榜": self.jx3cmd.saijierenwushiqiang,
            "赛季浩气战功榜": self.jx3cmd.saijihaoqiwushiqiang,
            "浩气神兵排行": self.jx3cmd.haoqishenbingbaojiawushiqiang,
            "恶人神兵排行": self.jx3cmd.erenshenbingbaojiawushiqiang,
            "浩气爱心排行": self.jx3cmd.haoqiaixinbanghuiwushiqiang,
            "恶人爱心排行": self.jx3cmd.erenaixinbanghuiwushiqiang,
            "恶人后勤排行": self.jx3cmd.erenhoudingyibaiqiang,
            "浩气后勤排行": self.jx3cmd.haoqihoudingyibaiqiang,
            "恶人英雄排行": self.jx3cmd.erenyingxiongwushiqiang,
            "浩气英雄排行": self.jx3cmd.haoqiyingxiongwushiqiang,
            "个人排行": self.jx3cmd.个人排行,
            "帮会排行": self.jx3cmd.帮会排行,
            "绝境战场": self.jx3cmd.绝境战场,
            "据点贡献": self.jx3cmd.据点贡献,
            "江湖榜": self.jx3cmd.江湖榜,
            "跨服名剑": self.jx3cmd.跨服名剑,
            "武林争霸": self.jx3cmd.武林争霸,
            "决斗挑战": self.jx3cmd.决斗挑战,
            "跨服名剑榜": self.jx3cmd.kuafumingjian,
            "武林争霸赛": self.jx3cmd.wulinzhengba,
            "捕快荣誉榜": self.jx3cmd.bukuai,
            "江湖浪客榜": self.jx3cmd.langke,
            "决斗挑战榜": self.jx3cmd.juedou,
            "资历分布": self.jx3cmd.zilifenbu,
            "外观搜索": self.jx3cmd.waiguansousuo,
            "阵营拍卖": self.jx3cmd.zhengyingpaimai,
            "的卢拍卖": self.jx3cmd.dilujilu,
            "金价": self.jx3cmd.jinjia,
            "物价": self.jx3cmd.wujia,
            "配方": self.jx3cmd.chengbeng,
            "万宝楼": self.jx3cmd.kanhao,
            "帮战": self.jx3cmd.bangzhanjilu,
            "沙盘": self.jx3cmd.shapan,
            "诛恶": self.jx3cmd.zhueevent,
            "名片": self.jx3cmd.jueshemingpian,
            "全部名片": self.jx3cmd.shuoyoumingpian,
            "随机名片": self.jx3cmd.shuijimingpian,
            "查询": self.jx3cmd.juesheqiyu,
            "汇总": self.jx3cmd.qiyuhuizong,
            "近期": self.jx3cmd.jinqiqiyu,
            "统计": self.jx3cmd.qiyutongji,
            "攻略": self.jx3cmd.qiyugonglue,
            "精耐": self.jx3cmd.jingnai,
            "百战": self.jx3cmd.baizhan,
            "副本掉落": self.jx3cmd.fubendiaoluo,
            "模拟黑本": self.jx3cmd.moniheiben,
            "试炼翻牌": self.jx3cmd.shilianfanpai,
            "成就": self.jx3cmd.chengjiu,
            "角色": self.jx3cmd.jueshe,
            "在线": self.jx3cmd.role_online,
            "属性": self.jx3cmd.shuxing,
            "装备": self.jx3cmd.zhuangbei,
            "阵眼": self.jx3cmd.zhenyan,
            "配装": self.jx3cmd.peizhuang,
            "资历排行": self.jx3cmd.zilipaixing,
            "技能": self.jx3cmd.jineng,
            "奇穴": self.jx3cmd.qixue,
            "聊天": self.jx3cmd.liaotian,
            "统战": self.jx3cmd.tongzhanyy,
            "小药": self.jx3cmd.xiaoyao,
            "花价": self.jx3cmd.huajia,
            "拜师": self.jx3cmd.baishi,
            "收徒": self.jx3cmd.shoutu,
            "维护": self.jx3cmd.weihu,
            "新闻": self.jx3cmd.xinwen,
            "招募": self.jx3cmd.tuanduizhaomu,
            "团长": self.jx3cmd.tuanzhang,
            "团牌": self.jx3cmd.tuanpai,
            "答案之书": self.jx3cmd.daanzhishu,
            "舔狗语录": self.jx3cmd.tiangou,
            "喝什么": self.jx3cmd.heshengme,
            "吃什么": self.jx3cmd.chishengme,
            "骚话": self.jx3cmd.shaohua,
            "渣男语录": self.jx3cmd.zhananyulu,
            "科举": self.jx3cmd.keju,
            "开服": self.jx3cmd.kaifu,
            "技改": self.jx3cmd.jigai,
            "掉落": self.jx3cmd.diaoluo,
            "宏": self.jx3cmd.hong,
            "资历": self.jx3cmd.zili,
            "交易行": self.jx3cmd.jiaoyihang,
        }

    def parse_message(self, text: str) -> list[str] | None:
        return strip_command_prefix(
            text,
            bool(self.prefix.get("enable")),
            self.prefix.get("text") or "",
            self.system_prefixes,
        )

    def _looks_like_command(self, text: str) -> bool:
        text = str(text or "").strip()
        if not text:
            return False
        head = match_system_prefix(text, self.system_prefixes)
        if not head:
            return False
        body = text[len(head):].strip()
        if not body:
            return False
        plugin_prefix = (self.prefix.get("text") or "").strip()
        if plugin_prefix:
            return body.startswith(plugin_prefix)
        return True

    def _load_system_prefixes(self) -> list[str]:
        try:
            config = getattr(self.context, "astrbot_config", None) or {}
            raw = config.get("wake_prefix")
        except Exception:
            raw = None
        return normalize_system_prefixes(raw)

    def _astrbot_admin_ids(self) -> list[str]:
        try:
            config = getattr(self.context, "astrbot_config", None) or {}
            raw = config.get("admins_id", [])
        except Exception:
            raw = []
        if isinstance(raw, str):
            values = raw.replace("，", ",").split(",")
        elif isinstance(raw, (list, tuple, set)):
            values = list(raw)
        else:
            values = []
        result = []
        for value in values:
            identity = str(value or "").strip()
            if identity and identity not in result:
                result.append(identity)
        return result

    def _event_umo(self, event: AstrMessageEvent) -> str:
        try:
            return str(event.unified_msg_origin or "").strip()
        except Exception:
            return ""

    def _sender_name(self, event: AstrMessageEvent) -> str:
        try:
            if hasattr(event, "get_sender_name") and callable(event.get_sender_name):
                name = str(event.get_sender_name() or "").strip()
                if name:
                    return name
        except Exception:
            pass
        try:
            message_obj = getattr(event, "message_obj", None)
            if message_obj:
                for owner in (getattr(message_obj, "user", None), getattr(message_obj, "sender", None)):
                    if owner is None:
                        continue
                    for attr in ("nickname", "card", "name", "user_name"):
                        value = getattr(owner, attr, None)
                        if value not in (None, ""):
                            return str(value).strip()
        except Exception:
            pass
        return self._sender_id(event)

    @staticmethod
    def _valid_display_name(value: object) -> bool:
        return valid_display_name(value)

    def _group_display_name(self, event: AstrMessageEvent) -> str:
        try:
            if hasattr(event, "get_group_name") and callable(event.get_group_name):
                name = str(event.get_group_name() or "").strip()
                if self._valid_display_name(name):
                    return name
        except Exception:
            pass
        try:
            message_obj = getattr(event, "message_obj", None)
            if message_obj:
                group = getattr(message_obj, "group", None)
                if group:
                    for attr in ("group_name", "name", "nickname"):
                        value = getattr(group, attr, None)
                        if self._valid_display_name(value):
                            return str(value).strip()
        except Exception:
            pass
        return ""

    def _event_display_name(self, event: AstrMessageEvent, fallback: object = "") -> str:
        try:
            group_id = str(event.get_group_id() or "").strip()
            if group_id:
                return resolve_display_name(
                    self._group_display_name(event),
                    fallback,
                    group_id,
                )
            sender = str(event.get_sender_id() or "").strip()
            name = self._sender_name(event)
            if name and name != sender:
                return name
            return f"私聊 {sender}" if sender else ""
        except Exception:
            return ""

    def _is_private(self, event: AstrMessageEvent) -> bool:
        try:
            if hasattr(event, "is_private_chat") and callable(event.is_private_chat):
                return bool(event.is_private_chat())
        except Exception:
            pass
        try:
            return not bool(event.get_group_id())
        except Exception:
            return False

    def _sender_id(self, event: AstrMessageEvent) -> str:
        try:
            return str(event.get_sender_id() or "").strip()
        except Exception:
            return ""

    def _is_astrbot_admin(self, event: AstrMessageEvent) -> bool:
        try:
            event_is_admin = bool(hasattr(event, "is_admin") and callable(event.is_admin) and event.is_admin())
        except Exception:
            event_is_admin = False
        return is_astrbot_admin(event_is_admin, self._sender_id(event), self._astrbot_admin_ids())

    async def _is_session_owner_admin(self, event: AstrMessageEvent, umo: str = "") -> bool:
        if self._is_astrbot_admin(event):
            return True
        umo = umo or self._event_umo(event)
        return await self.sessions.is_session_owner(
            umo,
            self._sender_id(event),
            self._sender_name(event),
        )

    async def _is_plugin_admin(self, event: AstrMessageEvent, umo: str = "") -> bool:
        if self._is_astrbot_admin(event):
            return True
        umo = umo or self._event_umo(event)
        return await self.sessions.is_manager(
            umo,
            self._sender_id(event),
            self._sender_name(event),
        )

    def _global_token(self) -> str:
        return str(self.conf.get("jx3api_token", "") or "").strip()

    def _global_ticket(self) -> str:
        return str(self.conf.get("jx3api_ticket", "") or "").strip()

    def _global_push_token(self) -> str:
        return str(
            self.conf.get("jx3api_push_token", "")
            or self.conf.get("jx3api_ws_token", "")
            or ""
        ).strip()

    async def _validation_token_for_group(self, row: dict | None) -> str:
        umo = str((row or {}).get("umo") or "").strip()
        if not umo:
            return ""
        _source, values = await self.sessions.resolve_credential_pool(umo, "token")
        return values[0] if values else ""

    async def _usable_push_token_for_group(self, row: dict | None) -> tuple[str, str]:
        umo = str((row or {}).get("umo") or "").strip()
        if not umo:
            return "", "当前会话未配置推送令牌。"
        source, values = await self.sessions.resolve_credential_pool(umo, "push_token")
        if not values:
            if source == "global_missing":
                return "", "未配置可用的全局推送令牌，请在全局配置页添加。"
            return "", "群属推送令牌可用池为空，请在失效原因处理后重试或先关闭推送。"
        from .credentials import inspect_token_status

        for value in values:
            state, reason, _remaining = await inspect_token_status(self.jx3api, value, "push_token")
            if state == "failed":
                if source == "group":
                    await self.sessions.remove_pool_credential(umo, "push_token", value, reason)
                elif source == "global":
                    await self.sessions.remove_global_credential("push_token", value, reason)
                continue
            if state == "unknown":
                return "", reason
            return value, ""
        return "", "推送令牌均已失效，已进入失效池。"

    async def _credential_stats_reply(
        self,
        event: AstrMessageEvent,
        kind: str,
    ):
        umo = self._event_umo(event)
        source, _values = await self.sessions.resolve_credential_pool(umo, kind)
        if source.startswith("group"):
            active = await self.sessions.list_credentials(umo, kind, "active")
            removed = await self.sessions.list_credentials(umo, kind, "removed")
            if not active and not removed:
                return hint_need_token(self.command_catalog)
            if not active:
                if kind == "push_token":
                    return hint_need_push_token(self.command_catalog)
                return hint_need_token(self.command_catalog)
        else:
            active = await self.sessions.list_global_credentials(kind, "active")
            removed = await self.sessions.list_global_credentials(kind, "removed")
            if not active and not removed:
                if kind == "push_token":
                    return hint_need_push_token(self.command_catalog)
                return hint_need_token(self.command_catalog)

        labels = {
            "token": ("群属接口令牌", "全局接口令牌"),
            "push_token": ("群属推送令牌", "全局推送令牌"),
        }
        group_label, global_label = labels[kind]
        blocks = []
        for index, row_data in enumerate(active, 1):
            data = await self.jx3api.token_stats(str(row_data.get("value") or ""), kind)
            body = data.get("data") if data.get("code") == 200 else (data.get("msg") or "查询失败")
            label = group_label if source.startswith("group") else global_label
            blocks.append(f"【{label} {index}】\n{body}")
        for index, row_data in enumerate(removed, 1):
            value = str(row_data.get("value") or "")
            data = await self.jx3api.token_stats(value, kind)
            body = data.get("data") if data.get("code") == 200 else (data.get("msg") or "查询失败")
            label = "群属失效池" if source.startswith("group") else "全局失效池"
            blocks.append(
                f"【{label} {index}】\n"
                f"当前查询：{body}\n"
                f"原因：{row_data.get('failure_reason') or '已失效'}\n"
                f"时间：{row_data.get('removed_at') or '未知'}"
            )
        return event.plain_result("\n\n".join(blocks))

    async def _call_handler_with_credentials(
        self,
        event: AstrMessageEvent,
        cmd_id: str,
        handler,
        args: list[str],
    ):
        token_required = cmd_id in NEED_TOKEN
        ticket_required = cmd_id in NEED_TICKET
        umo = self._event_umo(event)
        logger.info(
            "收到主动查询命令",
            extra={"log_source": "query", "log_umo": umo, "log_action": cmd_id},
        )

        async def runner(token: str, ticket: str):
            creds = set_request_credentials(token or None, ticket or None)
            try:
                return await self._call_with_auto_args(handler, event, args)
            finally:
                reset_request_credentials(creds)

        async def notify(message: str):
            await event.send(event.plain_result(message))

        return await execute_query_with_credentials(
            runner,
            jx3api=self.jx3api,
            sessions=self.sessions,
            umo=self._event_umo(event),
            cursors=self._credential_cursors,
            token_required=token_required,
            ticket_required=ticket_required,
            token_missing=hint_need_token(self.command_catalog),
            ticket_missing=hint_need_ticket(self.command_catalog),
            notify=notify,
        )

    def _log_query_result(self, umo: str, cmd_id: str, result):
        text = result.strip() if isinstance(result, str) else ""
        if text.startswith((
            "该功能需要",
            "未配置可用的",
            "接口令牌",
            "推栏标识",
            "推送令牌",
            "全局未配置",
        )) or ("尚未配置" in text and ("令牌" in text or "推栏标识" in text)):
            logger.warning(
                f"主动查询凭据不足: {text}",
                extra={"log_source": "query", "log_umo": umo, "log_action": cmd_id},
            )
            return
        if isinstance(result, str) and result.startswith(("接口令牌", "推栏标识")):
            logger.warning(
                f"主动查询凭据执行失败: {result}",
                extra={"log_source": "query", "log_umo": umo, "log_action": cmd_id},
            )
            return
        logger.info(
            "主动查询执行完成",
            extra={"log_source": "query", "log_umo": umo, "log_action": cmd_id},
        )

    async def _handle_admin_command(self, event: AstrMessageEvent, parts: list[str]):
        parsed = parse_admin_command(
            remap_admin_parts(parts, self.command_catalog),
            is_private=self._is_private(event),
            push_args=push_arg_map(getattr(self, "push_name_overrides", {}) or {}),
        )
        if parsed.error == GROUP_SECRET_FORBIDDEN:
            return event.plain_result(hint_group_secret(self.command_catalog))
        if parsed.error == "claim_private_only":
            return event.plain_result(hint_private_only_claim(self.command_catalog))
        if parsed.error == "group_manage_only":
            return event.plain_result(hint_group_only_manage(self.command_catalog))
        if parsed.error == "missing_server":
            bind = current_command_name(self.command_catalog, "绑定")
            return event.plain_result(f"用法：{bind} 区服名\n例如：{bind} 梦江南")
        if parsed.error == "missing_push_type":
            open_cmd = current_command_name(self.command_catalog, "打开")
            close_cmd = current_command_name(self.command_catalog, "关闭")
            notice = current_command_name(self.command_catalog, "通知管理")
            return event.plain_result(f"用法：{open_cmd} 事件类型 或 {close_cmd} 事件类型\n发送 {notice} 查看全部事件类型")
        if parsed.error == "missing_secret_args":
            token_cmd = current_command_name(self.command_catalog, "Token")
            ticket_cmd = current_command_name(self.command_catalog, "推栏")
            return event.plain_result(f"用法：{token_cmd} <UMO> <接口令牌> 或 {ticket_cmd} <UMO> <推栏标识>")
        if parsed.error == "missing_authorize_target":
            return event.plain_result(hint_authorize_usage(self.command_catalog))
        if parsed.error == "missing_manager_index":
            return event.plain_result(hint_deauthorize_usage(self.command_catalog))
        if parsed.error == "bad_mute_hours":
            mute_cmd = current_command_name(self.command_catalog, "闭嘴")
            return event.plain_result(f"用法：{mute_cmd} 或 {mute_cmd} 小时数（1-168）。")
        if parsed.error:
            return None

        if parsed.action == "claim":
            if parsed.value != CLAIM_PHRASE:
                return event.plain_result(hint_claim_phrase(self.command_catalog))
            ok, name = await self.sessions.claim_admin(self._sender_id(event), self._sender_name(event))
            if not ok:
                return event.plain_result(hint_claim_phrase(self.command_catalog))
            return event.plain_result(hint_claim_ok(name))

        if parsed.action in {"llm_mute", "llm_unmute"}:
            umo = self._event_umo(event)
            if parsed.action == "llm_unmute":
                was_muted = self.sessions.llm_muted(await self.sessions.get(umo))
                await self.sessions.clear_llm_mute(umo)
                return event.plain_result(
                    "已开启机器人对话。" if was_muted else "机器人对话当前是开启状态。"
                )
            hours = int(parsed.value)
            await self.sessions.set_llm_mute(umo, int(time.time()) + hours * 3600)
            return event.plain_result(
                f"已屏蔽机器人回复 {hours} 小时，{hours} 小时后自动恢复。"
            )

        if parsed.action in {"authorize", "deauthorize", "list_admins"}:
            if not await self._is_session_owner_admin(event):
                return event.plain_result(hint_need_claim(self.command_catalog))
            umo = self._event_umo(event)
            if parsed.action == "authorize":
                uid, name = mentioned_target(event)
                if not uid and not name:
                    return event.plain_result(hint_authorize_usage(self.command_catalog))
                ok, msg = await self.sessions.add_manager(umo, uid, name)
                if not ok:
                    return event.plain_result(msg)
                viewer = current_command_name(self.command_catalog, "查看管理")
                return event.plain_result(f"已授权管理员：{name or uid}\n发送 {viewer} 可查看当前管理员列表。")
            if parsed.action == "deauthorize":
                ok, msg = await self.sessions.remove_manager(umo, parsed.value)
                return event.plain_result(msg)
            snapshot = await self.sessions.manager_snapshot(umo)
            if not snapshot:
                return event.plain_result(hint_list_admins_empty(self.command_catalog))
            manager_row = await self.sessions.get(umo)
            return await self.jx3cmd.T2I_image_msg(
                event,
                lambda: self.jx3api.view_managers(
                    self._event_display_name(event, (manager_row or {}).get("display_name")),
                    snapshot,
                ),
            )

        if parsed.action == "token_stats":
            umo = self._event_umo(event)
            if not await self._is_plugin_admin(event, umo=umo):
                return event.plain_result(hint_need_claim(self.command_catalog))
            return await self._credential_stats_reply(event, "token")

        if parsed.action == "push_token_stats":
            umo = self._event_umo(event)
            if not await self._is_plugin_admin(event, umo=umo):
                return event.plain_result(hint_need_claim(self.command_catalog))
            return await self._credential_stats_reply(event, "push_token")

        if parsed.action == "bind":
            umo = self._event_umo(event)
            current = await self.sessions.get(umo)
            if not can_bind_session(
                self._is_astrbot_admin(event),
                (current or {}).get("claim_identity"),
                self._sender_id(event),
            ):
                return event.plain_result(hint_need_claim(self.command_catalog))
            official = canonical_server(self.server_catalog, parsed.value)
            if not official:
                return event.plain_result("未识别的区服。请使用正式区服名或已配置的别名。")
            await self.sessions.bind_server(
                umo,
                official,
                self._event_display_name(event, (current or {}).get("display_name")),
                is_private=self._is_private(event),
            )
            if self._is_astrbot_admin(event):
                await self.sessions.set_session_claim(
                    umo,
                    self._sender_id(event),
                    self._sender_name(event),
                    claim_type="astrbot_admin",
                    force=True,
                )
            else:
                await self.sessions.set_session_claim(
                    umo,
                    self._sender_id(event),
                    self._sender_name(event),
                    claim_type="claimant",
                )
            return event.plain_result(hint_bind_ok(official))

        if parsed.action in {"open_push", "close_push"}:
            umo = self._event_umo(event)
            if not await self._is_plugin_admin(event, umo=umo):
                return event.plain_result(hint_need_claim(self.command_catalog))
            await self.sessions.ensure(
                umo,
                self._event_display_name(event),
                is_private=self._is_private(event),
            )
            row = await self.sessions.get(umo)
            if parsed.action == "open_push" and parsed.value not in FREE_PUSH_ACTIONS:
                push_token, detail = await self._usable_push_token_for_group(row)
                if not push_token:
                    return event.plain_result(f"推送令牌校验失败：{detail}")
            ok, msg = await self.sessions.set_push(umo, parsed.value, parsed.action == "open_push")
            if not ok:
                return event.plain_result(hint_push_need_bind(self.command_catalog))
            await self.jx3at.refresh_jobs()
            return event.plain_result(hint_push_ok(
                parsed.value,
                parsed.action == "open_push",
                self.command_catalog,
                label=parsed.label,
            ))

        if parsed.action in {"set_token", "set_ticket"}:
            target = parsed.target.strip()
            if not is_group_umo(target):
                return event.plain_result("目标 UMO 必须是群聊会话。请先在目标群发送 sid 复制 UMO。")
            row = await self.sessions.get(target)
            if not row:
                return event.plain_result(hint_umo_invalid())
            value = parsed.value.strip()
            if not value:
                label = "接口令牌" if parsed.action == "set_token" else "推栏标识"
                return event.plain_result(f"请填写需要保存的 {label}。")
            if "," in value or "，" in value:
                return event.plain_result("一次只能添加一条，请分次添加。")
            existing = await self.sessions.get_credential(target, "token" if parsed.action == "set_token" else "ticket", value)
            if existing and existing.get("status") == "active":
                label = "接口令牌" if parsed.action == "set_token" else "推栏标识"
                return event.plain_result(f"该{label}已在可用池中。")
            if parsed.action == "set_token":
                from .credentials import validate_pool_token

                ok, message, _remaining = await validate_pool_token(self.jx3api, value, "token")
                if not ok:
                    return event.plain_result(f"接口令牌校验失败：{message}")
                await self.sessions.add_active_credential(target, "token", value)
                return event.plain_result(
                    hint_secret_saved("token", target)
                    + "\n已通过 JX3API 校验，并加入群属接口令牌池。"
                )
            from .credentials import validate_pool_ticket

            probe_token = await self._validation_token_for_group(row)
            if not probe_token:
                return event.plain_result("校验推栏标识需要可用的 JX3API 接口令牌。")
            ok, message, _retryable = await validate_pool_ticket(self.jx3api, value, probe_token)
            if not ok:
                return event.plain_result(f"推栏标识校验失败：{message}")
            await self.sessions.add_active_credential(target, "ticket", value)
            return event.plain_result(
                hint_secret_saved("ticket", target)
                + "\n已通过真实接口校验，并加入群属推栏标识池。"
            )
        if parsed.action == "set_push_token":
            target = parsed.target.strip()
            if not is_group_umo(target):
                return event.plain_result("目标 UMO 必须是群聊会话。请先在目标群发送 sid 复制 UMO。")
            row = await self.sessions.get(target)
            if not row:
                return event.plain_result(hint_umo_invalid())
            value = parsed.value.strip()
            if not value:
                return event.plain_result("请填写需要添加的推送令牌。")
            if "," in value or "，" in value:
                return event.plain_result("一次只能添加一条推送令牌。")
            existing = await self.sessions.get_credential(target, "push_token", value)
            if existing and existing.get("status") == "active":
                return event.plain_result("该推送令牌已在可用池中。")
            from .credentials import validate_pool_token

            ok, message, _remaining = await validate_pool_token(self.jx3api, value, "push_token")
            if not ok:
                return event.plain_result(f"推送令牌校验失败：{message}")
            await self.sessions.add_active_credential(target, "push_token", value)
            await self.jx3at.refresh_jobs()
            return event.plain_result(
                hint_secret_saved("push_token", target)
                + "\n已通过 JX3API 校验，并加入群属推送令牌池。"
            )
        return None

    async def _call_with_auto_args(self, handler, event: AstrMessageEvent, args: list[str]):
        sig = inspect.signature(handler)
        params = list(sig.parameters.values())
        call_args = []
        arg_index = 0
        for p in params:
            if p.name == "self":
                continue
            if p.name == "event":
                call_args.append(event)
                continue
            if arg_index < len(args):
                raw = args[arg_index]
                arg_index += 1
                try:
                    if p.annotation is int:
                        call_args.append(int(raw))
                    elif p.annotation is float:
                        call_args.append(float(raw))
                    else:
                        call_args.append(raw)
                except Exception:
                    call_args.append(p.default)
            else:
                if p.default is not inspect._empty:
                    call_args.append(p.default)
                else:
                    raise ValueError(f"缺少参数: {p.name}")
        return await handler(*call_args)

    async def _run_menu_choice(
        self,
        event: AstrMessageEvent,
        choice: int,
        ids: tuple[str, ...],
        args: list[str],
    ):
        if choice < 1 or choice > len(ids):
            await event.send(event.plain_result("无效序号，结束会话"))
            return
        result = await self._exec_menu_command(event, ids[choice - 1], list(args))
        if result is not None:
            await event.send(event.plain_result(result) if isinstance(result, str) else result)

    async def _exec_menu_command(
        self,
        event: AstrMessageEvent,
        cmd_id: str,
        args: list[str],
    ):
        handler = self.command_map.get(cmd_id)
        if not handler:
            return event.plain_result("该功能暂不可用，请稍后再试。")

        row = await self.sessions.ensure(
            self._event_umo(event),
            self._event_display_name(event),
            is_private=self._is_private(event),
        )
        bound = (row.get("server") or "").strip()
        injected = inject_server_args(
            cmd_id,
            args,
            bound,
            resolver=lambda name: canonical_server(self.server_catalog, name),
        )
        if injected == UNBOUND_SERVER:
            return event.plain_result(hint_unbound(self.command_catalog))
        if injected == UNKNOWN_SERVER:
            return event.plain_result(hint_unknown_server())
        args = injected

        try:
            result = await self._call_handler_with_credentials(
                event, cmd_id, handler, args
            )
            self._log_query_result(self._event_umo(event), cmd_id, result)
            return result
        except Exception as e:
            logger.exception(
                f"菜单子命令执行失败: {cmd_id}, error={e}",
                extra={"log_source": "query", "log_action": cmd_id},
            )
            return event.plain_result(format_command_error(cmd_id, e, self.command_catalog))

    async def _run_with_credentials(self, event: AstrMessageEvent, action):
        """菜单类命令：先把令牌注入本次上下文，菜单里选中的项才带得上令牌。"""
        async def runner(token: str, ticket: str):
            creds = set_request_credentials(token or None, ticket or None)
            try:
                return await action()
            finally:
                reset_request_credentials(creds)

        return await execute_query_with_credentials(
            runner,
            jx3api=self.jx3api,
            sessions=self.sessions,
            umo=self._event_umo(event),
            cursors=self._credential_cursors,
            token_required=False,
            ticket_required=False,
            token_missing=hint_need_token(self.command_catalog),
            ticket_missing=hint_need_ticket(self.command_catalog),
        )

    async def _cmd_ranking(self, event: AstrMessageEvent, args: list[str], bound: str = ""):
        injected = inject_optional_server_args(
            "排行榜",
            args,
            bound,
            resolver=lambda name: canonical_server(self.server_catalog, name),
        )
        if injected == UNKNOWN_SERVER:
            return event.plain_result(hint_unknown_server())
        return await self._run_with_credentials(
            event, lambda: self.jx3cmd.rank_root_menu(event, injected[0])
        )

    async def _cmd_rank_direct(self, event: AstrMessageEvent, label: str, kind: str, args: list[str], row: dict):
        """直接发榜单名：可用「<榜单名> 服务器」指定区服。"""
        bound = (row.get("server") or "").strip()
        injected = inject_optional_server_args(
            "排行榜",
            args,
            bound,
            resolver=lambda name: canonical_server(self.server_catalog, name),
        )
        if injected == UNBOUND_SERVER:
            return event.plain_result(hint_unbound(self.command_catalog))
        if injected == UNKNOWN_SERVER:
            return event.plain_result(hint_unknown_server())
        return await self._run_with_credentials(
            event, lambda: self.jx3cmd._run_rank_entry(event, label, kind, injected[0])
        )

    async def _cmd_zhangong(self, event: AstrMessageEvent, args: list[str]):
        camp = (args[0] if args else "").strip()
        if camp in {"恶人", "恶人谷"}:
            ids = self.jx3cmd.ZHANGONG_EWE
        elif camp in {"浩气", "浩气盟"}:
            ids = self.jx3cmd.ZHANGONG_HAO
        elif camp:
            return event.plain_result(hint_command_usage("战功榜", self.command_catalog))
        else:
            ids = self.jx3cmd.ZHANGONG_ALL
        async def runner(choice: int, reply_event: AstrMessageEvent):
            await self._run_menu_choice(reply_event, choice, ids, [])
        await self.jx3cmd.send_command_menu(event, "战功榜", ids, runner)

    async def _cmd_card(self, event: AstrMessageEvent, args: list[str]):
        if not args:
            return event.plain_result(hint_command_usage("名片", self.command_catalog))
        ids = self.jx3cmd.CARD_IDS
        async def runner(choice: int, reply_event: AstrMessageEvent):
            await self._run_menu_choice(reply_event, choice, ids, list(args))
        await self.jx3cmd.send_command_menu(event, "名片", ids, runner)

    @filter.on_waiting_llm_request()
    async def on_llm_waiting(self, event: AstrMessageEvent):
        """静音期间只拦没人点名的请求：主动消息、主动插话、平台内置接话。"""
        if event.get_platform_name() == "cron":
            return
        row = await self.sessions.get(self._event_umo(event))
        if not self.sessions.llm_muted(row):
            return
        segments = getattr(getattr(event, "message_obj", None), "message", None) or []
        text = (getattr(event, "message_str", "") or "").strip()
        if (segments or text) and getattr(event, "is_at_or_wake_command", False):
            return
        event.stop_event()

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_all_message(self, event: AstrMessageEvent):
        if not self.command_map:
            return
        bot_at = mentioned_bot(event)
        clean_text = message_text_without_bot_mentions(event)
        parts = self.parse_message(clean_text)
        if self._is_private(event):
            if not parts:
                return
            normalized = remap_admin_parts(parts, self.command_catalog)
            trigger = normalized[0]
            if trigger.lower() == "token":
                trigger = "Token"
            if trigger in {"张嘴", "闭嘴"}:
                event.stop_event()
                yield event.plain_result("私聊不受影响，请在群里使用。")
                return
            if trigger not in PRIVATE_ONLY_COMMAND_IDS:
                return
            admin_ret = await self._handle_admin_command(event, parts)
            if admin_ret is not None:
                event.stop_event()
                yield admin_ret
            return
        if not parts:
            if bot_at:
                await self.sessions.ensure(
                    self._event_umo(event),
                    self._event_display_name(event),
                    is_private=self._is_private(event),
                )
                # 不 yield 自造 ProviderRequest：那会绕过 AstrBot 的人格、会话历史与技能注入。
                event.is_wake = True
                event.is_at_or_wake_command = True
                event.message_str = clean_text or "你好"
            return

        umo = self._event_umo(event)
        row = await self.sessions.ensure(
            umo,
            self._event_display_name(event),
            is_private=self._is_private(event),
        )
        row = await ensure_group_display_name(self.context, self.sessions, umo, row)
        if self._is_astrbot_admin(event):
            await self.sessions.reconcile_astrbot_admin_session(
                umo,
                self._sender_id(event),
                self._sender_name(event),
            )
            row = await self.sessions.get(umo) or row
        claim_and_voice_cmds = {"认领", "张嘴", "闭嘴"}
        if (
            not self.sessions.is_bot_enabled(row)
            and not bot_at
            and remap_admin_parts(parts, self.command_catalog)[0] not in claim_and_voice_cmds
        ):
            return

        admin_ret = await self._handle_admin_command(event, parts)
        if admin_ret is not None:
            event.stop_event()
            yield admin_ret
            return

        trigger, *args = parts
        cmd = resolve_command(self.command_catalog, trigger)
        if not cmd:
            rank_kind = match_rank_name(trigger)
            if rank_kind:
                event.stop_event()
                yield await self._cmd_rank_direct(event, trigger, rank_kind[1], args, row)
                return
            if bot_at:
                event.is_wake = True
                event.is_at_or_wake_command = True
                event.message_str = clean_text or "你好"
                return
            if self._looks_like_command(event.message_str):
                suggested = suggest_command(self.command_catalog, trigger)
                if suggested:
                    event.stop_event()
                    yield event.plain_result(hint_command_usage(suggested, self.command_catalog))
                    return
            return

        if cmd in {"排行榜", "战功榜"}:
            event.stop_event()
            if cmd == "排行榜":
                yield await self._cmd_ranking(event, args, (row.get("server") or "").strip())
            else:
                yield await self._cmd_zhangong(event, args)
            return
        if cmd == "通知管理":
            event.stop_event()
            yield await self.jx3cmd.notice_manage(
                event,
                display_name=self._event_display_name(event, row.get("display_name")),
                server=(row.get("server") or "").strip() or "未绑定",
                enabled=await self.sessions.enabled_actions(umo),
            )
            return
        if cmd == "功能":
            event.stop_event()
            yield await self.jx3cmd.helps(
                event,
                display_name=self._event_display_name(event, row.get("display_name")),
                server=(row.get("server") or "").strip(),
            )
            return

        handler = self.command_map.get(cmd)
        if not handler:
            return

        bound = (row.get("server") or "").strip()
        injected = inject_server_args(
            cmd,
            args,
            bound,
            resolver=lambda name: canonical_server(self.server_catalog, name),
        )
        if injected == UNBOUND_SERVER:
            event.stop_event()
            yield event.plain_result(hint_unbound(self.command_catalog))
            return
        if injected == UNKNOWN_SERVER:
            event.stop_event()
            yield event.plain_result(hint_unknown_server())
            return
        args = injected

        if cmd == "名片":
            event.stop_event()
            yield await self._cmd_card(event, args)
            return

        try:
            event.stop_event()
            ret = await self._call_handler_with_credentials(
                event, cmd, handler, args
            )
            self._log_query_result(umo, cmd, ret)
            if ret is not None:
                yield event.plain_result(ret) if isinstance(ret, str) else ret
        except Exception as e:
            logger.exception(
                f"指令执行失败: {cmd}, error={e}",
                extra={"log_source": "query", "log_umo": umo, "log_action": cmd},
            )
            yield event.plain_result(format_command_error(cmd, e, self.command_catalog))
