from __future__ import annotations

from unicodedata import category
from difflib import SequenceMatcher

from .server_catalog import parse_aliases
from .plugin_log import logger

DEFAULT_COMMAND_ROWS = [
    {
        'id': '角色',
        'group': '角色通用',
        'command': '角色',
        'command_tpl': '角色 [服务器] [角色]',
        'desc': '角色通用 / 角色',
    },
    {
        'id': '在线',
        'group': '角色通用',
        'command': '在线',
        'command_tpl': '在线 [服务器] [角色]',
        'desc': '角色通用 / 在线状态',
    },
    {
        'id': '属性',
        'group': '角色通用',
        'command': '属性',
        'command_tpl': '属性 [服务器] [角色]',
        'desc': '角色通用 / 装备属性',
    },
    {
        'id': '装备',
        'group': '角色通用',
        'command': '装备',
        'command_tpl': '装备 [服务器] 角色 心法 类型',
        'desc': '角色通用 / 指定配装',
    },
    {
        'id': '名片',
        'group': '角色通用',
        'command': '名片',
        'command_tpl': '名片 [服务器] [角色]',
        'desc': '角色通用 / 名片',
    },
    {
        'id': '全部名片',
        'group': '角色通用',
        'command': '全部名片',
        'command_tpl': '全部名片 [服务器] [角色]',
        'desc': '角色通用 / 全部名片',
    },
    {
        'id': '随机名片',
        'group': '角色通用',
        'command': '随机名片',
        'command_tpl': '随机名片 [服务器] [门派] [体型]',
        'desc': '角色通用 / 随机名片',
    },
    {
        'id': '聊天',
        'group': '角色通用',
        'command': '聊天',
        'command_tpl': '聊天 [服务器] [角色] [条数] [页数]',
        'desc': '角色通用 / 聊天',
    },
    {
        'id': '日常',
        'group': '日常活动',
        'command': '日常',
        'command_tpl': '日常 | 日常 [天数]',
        'desc': '日常活动 / 日常',
    },
    {
        'id': '日常预测',
        'group': '日常活动',
        'command': '日常预测',
        'command_tpl': '日常预测',
        'desc': '日常活动 / 日常预测',
    },
    {
        'id': '开服',
        'group': '日常活动',
        'command': '开服',
        'command_tpl': '开服 | 开服 [服务器]',
        'desc': '日常活动 / 开服',
    },
    {
        'id': '科举',
        'group': '日常活动',
        'command': '科举',
        'command_tpl': '科举 [题目] [条数]',
        'desc': '日常活动 / 科举',
    },
    {
        'id': '新闻',
        'group': '日常活动',
        'command': '新闻',
        'command_tpl': '新闻 [数量]',
        'desc': '日常活动 / 新闻',
    },
    {
        'id': '维护',
        'group': '日常活动',
        'command': '维护',
        'command_tpl': '维护 [数量]',
        'desc': '日常活动 / 维护',
    },
    {
        'id': '技改',
        'group': '日常活动',
        'command': '技改',
        'command_tpl': '技改',
        'desc': '日常活动 / 技改',
    },
    {
        'id': '楚天社',
        'group': '日常活动',
        'command': '楚天社',
        'command_tpl': '楚天社',
        'desc': '日常活动 / 楚天社',
    },
    {
        'id': '云从社',
        'group': '日常活动',
        'command': '云从社',
        'command_tpl': '云从社',
        'desc': '日常活动 / 云从社',
    },
    {
        'id': '披风会',
        'group': '日常活动',
        'command': '披风会',
        'command_tpl': '披风会',
        'desc': '日常活动 / 披风会',
    },
    {
        'id': '穹野卫',
        'group': '日常活动',
        'command': '穹野卫',
        'command_tpl': '穹野卫',
        'desc': '日常活动 / 穹野卫',
    },
    {
        'id': '查询',
        'group': '休闲奇遇',
        'command': '查询',
        'command_tpl': '查询 [服务器] [角色]',
        'desc': '休闲奇遇 / 角色奇遇',
    },
    {
        'id': '汇总',
        'group': '休闲奇遇',
        'command': '汇总',
        'command_tpl': '汇总 [服务器] [天数]',
        'desc': '休闲奇遇 / 汇总',
    },
    {
        'id': '近期',
        'group': '休闲奇遇',
        'command': '近期',
        'command_tpl': '近期 [服务器] [数量]',
        'desc': '休闲奇遇 / 近期',
    },
    {
        'id': '统计',
        'group': '休闲奇遇',
        'command': '统计',
        'command_tpl': '统计 [奇遇] [服务器] [数量]',
        'desc': '休闲奇遇 / 统计',
    },
    {
        'id': '攻略',
        'group': '休闲奇遇',
        'command': '攻略',
        'command_tpl': '攻略 [奇遇]',
        'desc': '休闲奇遇 / 攻略',
    },
    {
        'id': '成就',
        'group': '休闲奇遇',
        'command': '成就',
        'command_tpl': '成就 [服务器] [角色]',
        'desc': '休闲奇遇 / 成就',
    },
    {
        'id': '资历',
        'group': '休闲奇遇',
        'command': '资历',
        'command_tpl': '资历 [服务器] [角色]',
        'desc': '休闲奇遇 / 资历',
    },
    {
        'id': '资历分布',
        'group': '休闲奇遇',
        'command': '资历分布',
        'command_tpl': '资历分布 [服务器] [角色] [分类]',
        'desc': '休闲奇遇 / 资历分布',
    },
    {
        'id': '资历排行',
        'group': '休闲奇遇',
        'command': '资历排行',
        'command_tpl': '资历排行 [服务器] [门派]',
        'desc': '休闲奇遇 / 资历排行',
    },
    {
        'id': '马场',
        'group': '休闲奇遇',
        'command': '马场',
        'command_tpl': '马场 | 马场 [服务器]',
        'desc': '休闲奇遇 / 马场',
    },
    {
        'id': '刷马',
        'group': '休闲奇遇',
        'command': '刷马',
        'command_tpl': '刷马 | 刷马 [服务器]',
        'desc': '休闲奇遇 / 刷马',
    },
    {
        'id': '赤兔',
        'group': '休闲奇遇',
        'command': '赤兔',
        'command_tpl': '赤兔',
        'desc': '休闲奇遇 / 赤兔',
    },
    {
        'id': '本周赤兔',
        'group': '休闲奇遇',
        'command': '本周赤兔',
        'command_tpl': '本周赤兔',
        'desc': '休闲奇遇 / 本周赤兔',
    },
    {
        'id': '配装',
        'group': '秘境百战',
        'command': '配装',
        'command_tpl': '配装 [心法] [类型]',
        'desc': '秘境百战 / 配装',
    },
    {
        'id': '宏',
        'group': '秘境百战',
        'command': '宏',
        'command_tpl': '宏 [心法]',
        'desc': '秘境百战 / 宏',
    },
    {
        'id': '技能',
        'group': '秘境百战',
        'command': '技能',
        'command_tpl': '技能 [心法]',
        'desc': '秘境百战 / 技能',
    },
    {
        'id': '奇穴',
        'group': '秘境百战',
        'command': '奇穴',
        'command_tpl': '奇穴 [心法]',
        'desc': '秘境百战 / 奇穴',
    },
    {
        'id': '阵眼',
        'group': '秘境百战',
        'command': '阵眼',
        'command_tpl': '阵眼 [心法]',
        'desc': '秘境百战 / 阵眼',
    },
    {
        'id': '精耐',
        'group': '秘境百战',
        'command': '精耐',
        'command_tpl': '精耐 [服务器] [角色]',
        'desc': '秘境百战 / 精耐',
    },
    {
        'id': '百战',
        'group': '秘境百战',
        'command': '百战',
        'command_tpl': '百战',
        'desc': '秘境百战 / 百战',
    },
    {
        'id': '副本掉落',
        'group': '秘境百战',
        'command': '副本掉落',
        'command_tpl': '副本掉落 [副本] [首领]',
        'desc': '秘境百战 / 副本掉落',
    },
    {
        'id': '模拟黑本',
        'group': '秘境百战',
        'command': '模拟黑本',
        'command_tpl': '模拟黑本 [副本] [首领]',
        'desc': '秘境百战 / 模拟黑本',
    },
    {
        'id': '试炼翻牌',
        'group': '秘境百战',
        'command': '试炼翻牌',
        'command_tpl': '试炼翻牌 [次数] [层数]',
        'desc': '秘境百战 / 试炼翻牌',
    },
    {
        'id': '小药',
        'group': '秘境百战',
        'command': '小药',
        'command_tpl': '小药 [心法]',
        'desc': '秘境百战 / 小药',
    },
    {
        'id': '招募',
        'group': '秘境百战',
        'command': '招募',
        'command_tpl': '招募 [服务器] [副本]',
        'desc': '秘境百战 / 招募',
    },
    {
        'id': '团长',
        'group': '秘境百战',
        'command': '团长',
        'command_tpl': '团长 [服务器] [名称]',
        'desc': '秘境百战 / 团长',
    },
    {
        'id': '团牌',
        'group': '秘境百战',
        'command': '团牌',
        'command_tpl': '团牌 [服务器] [内容]',
        'desc': '秘境百战 / 团牌',
    },
    {
        'id': '战绩',
        'group': '阵营竞技',
        'command': '战绩',
        'command_tpl': '战绩 [服务器] [角色] [模式]',
        'desc': '阵营竞技 / 战绩',
    },
    {
        'id': '沙盘',
        'group': '阵营竞技',
        'command': '沙盘',
        'command_tpl': '沙盘 | 沙盘 [服务器]',
        'desc': '阵营竞技 / 各据点归属帮会与阵营、本周被献祭（防守）次数',
    },
    {
        'id': '统战',
        'group': '阵营竞技',
        'command': '统战',
        'command_tpl': '统战 [服务器]',
        'desc': '阵营竞技 / 统战',
    },
    {
        'id': '诛恶',
        'group': '阵营竞技',
        'command': '诛恶',
        'command_tpl': '诛恶 [服务器]',
        'desc': '阵营竞技 / 诛恶',
    },
    {
        'id': '帮战',
        'group': '阵营竞技',
        'command': '帮战',
        'command_tpl': '帮战 [服务器]',
        'desc': '阵营竞技 / 帮战',
    },
    {
        'id': '阵营拍卖',
        'group': '阵营竞技',
        'command': '阵营拍卖',
        'command_tpl': '阵营拍卖 [服务器] [物品] [数量]',
        'desc': '阵营竞技 / 阵营拍卖',
    },
    {
        'id': '的卢拍卖',
        'group': '阵营竞技',
        'command': '的卢拍卖',
        'command_tpl': '的卢拍卖 [服务器]',
        'desc': '阵营竞技 / 的卢拍卖',
    },
    {
        'id': '金价',
        'group': '物品交易',
        'command': '金价',
        'command_tpl': '金价 | 金价 [服务器] [数量]',
        'desc': '物品交易 / 金价',
    },
    {
        'id': '物价',
        'group': '物品交易',
        'command': '物价',
        'command_tpl': '物价 [外观] [服务器]',
        'desc': '物品交易 / 物价',
    },
    {
        'id': '外观搜索',
        'group': '物品交易',
        'command': '外观搜索',
        'command_tpl': '外观搜索 [关键词]',
        'desc': '物品交易 / 外观搜索',
    },
    {
        'id': '交易行',
        'group': '物品交易',
        'command': '交易行',
        'command_tpl': '交易行 [服务器] [物品]',
        'desc': '物品交易 / 交易行',
    },
    {
        'id': '万宝楼',
        'group': '物品交易',
        'command': '万宝楼',
        'command_tpl': '万宝楼 [编号]',
        'desc': '物品交易 / 万宝楼',
    },
    {
        'id': '花价',
        'group': '物品交易',
        'command': '花价',
        'command_tpl': '花价 [服务器] [名称] [地图]',
        'desc': '物品交易 / 花价',
    },
    {
        'id': '配方',
        'group': '物品交易',
        'command': '配方',
        'command_tpl': '配方 [服务器] [物品]',
        'desc': '物品交易 / 配方',
    },
    {
        'id': '掉落',
        'group': '物品交易',
        'command': '掉落',
        'command_tpl': '掉落 [物品] [服务器] [数量]',
        'desc': '物品交易 / 掉落',
    },
    {
        'id': '拜师',
        'group': '社交娱乐',
        'command': '拜师',
        'command_tpl': '拜师 [服务器] [关键词]',
        'desc': '社交娱乐 / 拜师',
    },
    {
        'id': '收徒',
        'group': '社交娱乐',
        'command': '收徒',
        'command_tpl': '收徒 [服务器] [关键词]',
        'desc': '社交娱乐 / 收徒',
    },
    {
        'id': '烟花',
        'group': '社交娱乐',
        'command': '烟花',
        'command_tpl': '烟花 [服务器] [角色]',
        'desc': '社交娱乐 / 烟花',
    },
    {
        'id': '骚话',
        'group': '社交娱乐',
        'command': '骚话',
        'command_tpl': '骚话',
        'desc': '社交娱乐 / 骚话',
    },
    {
        'id': '答案之书',
        'group': '社交娱乐',
        'command': '答案之书',
        'command_tpl': '答案之书',
        'desc': '社交娱乐 / 答案之书',
    },
    {
        'id': '舔狗语录',
        'group': '社交娱乐',
        'command': '舔狗语录',
        'command_tpl': '舔狗语录',
        'desc': '社交娱乐 / 舔狗语录',
    },
    {
        'id': '喝什么',
        'group': '社交娱乐',
        'command': '喝什么',
        'command_tpl': '喝什么',
        'desc': '社交娱乐 / 喝什么',
    },
    {
        'id': '吃什么',
        'group': '社交娱乐',
        'command': '吃什么',
        'command_tpl': '吃什么',
        'desc': '社交娱乐 / 吃什么',
    },
    {
        'id': '渣男语录',
        'group': '社交娱乐',
        'command': '渣男语录',
        'command_tpl': '渣男语录',
        'desc': '社交娱乐 / 渣男语录',
    },
    {
        'id': '排行榜',
        'group': '排行榜单',
        'command': '排行榜',
        'command_tpl': '排行榜',
        'desc': '排行榜单 / 排行榜',
    },
    {
        'id': '战功榜',
        'group': '排行榜单',
        'command': '战功榜',
        'command_tpl': '战功榜 [阵营]',
        'desc': '排行榜单 / 战功榜',
    },
    {
        'id': '名剑排行',
        'group': '排行榜单',
        'command': '名剑排行',
        'command_tpl': '名剑排行 [模式] [数量]',
        'desc': '排行榜单 / 名剑排行',
    },
    {
        'id': '名剑统计',
        'group': '排行榜单',
        'command': '名剑统计',
        'command_tpl': '名剑统计 [模式]',
        'desc': '排行榜单 / 名剑统计',
    },
    {
        'id': '跨服名剑',
        'group': '排行榜单',
        'command': '跨服名剑',
        'command_tpl': '跨服名剑 [服务器|全服]',
        'desc': '排行榜单 / 跨服名剑',
    },
    {
        'id': '跨服名剑榜',
        'group': '排行榜单',
        'command': '跨服名剑榜',
        'command_tpl': '跨服名剑榜 [服务器] [模式]',
        'desc': '排行榜单 / 跨服名剑榜',
    },
    {
        'id': '武林争霸',
        'group': '排行榜单',
        'command': '武林争霸',
        'command_tpl': '武林争霸',
        'desc': '排行榜单 / 武林争霸',
    },
    {
        'id': '武林争霸赛',
        'group': '排行榜单',
        'command': '武林争霸赛',
        'command_tpl': '武林争霸赛 [阵营]',
        'desc': '排行榜单 / 武林争霸赛',
    },
    {
        'id': '决斗挑战',
        'group': '排行榜单',
        'command': '决斗挑战',
        'command_tpl': '决斗挑战 [服务器|全服]',
        'desc': '排行榜单 / 决斗挑战',
    },
    {
        'id': '决斗挑战榜',
        'group': '排行榜单',
        'command': '决斗挑战榜',
        'command_tpl': '决斗挑战榜 [服务器|全服] [公开/私密]',
        'desc': '排行榜单 / 决斗挑战榜',
    },
    {
        'id': '绝境战场',
        'group': '排行榜单',
        'command': '绝境战场',
        'command_tpl': '绝境战场 [服务器|全服]',
        'desc': '排行榜单 / 绝境战场',
    },
    {
        'id': '据点贡献',
        'group': '排行榜单',
        'command': '据点贡献',
        'command_tpl': '据点贡献 [服务器|全服]',
        'desc': '排行榜单 / 据点贡献',
    },
    {
        'id': '江湖榜',
        'group': '排行榜单',
        'command': '江湖榜',
        'command_tpl': '江湖榜 [服务器|全服]',
        'desc': '排行榜单 / 江湖榜',
    },
    {
        'id': '江湖浪客榜',
        'group': '排行榜单',
        'command': '江湖浪客榜',
        'command_tpl': '江湖浪客榜 [服务器|全服]',
        'desc': '排行榜单 / 江湖浪客榜',
    },
    {
        'id': '捕快荣誉榜',
        'group': '排行榜单',
        'command': '捕快荣誉榜',
        'command_tpl': '捕快荣誉榜 [服务器|全服]',
        'desc': '排行榜单 / 捕快荣誉榜',
    },
    {
        'id': '本周恶人战功榜',
        'group': '排行榜单',
        'command': '本周恶人战功榜',
        'command_tpl': '本周恶人战功榜 [服务器]',
        'desc': '排行榜单 / 本周恶人战功榜',
    },
    {
        'id': '本周浩气战功榜',
        'group': '排行榜单',
        'command': '本周浩气战功榜',
        'command_tpl': '本周浩气战功榜 [服务器]',
        'desc': '排行榜单 / 本周浩气战功榜',
    },
    {
        'id': '上周恶人战功榜',
        'group': '排行榜单',
        'command': '上周恶人战功榜',
        'command_tpl': '上周恶人战功榜 [服务器]',
        'desc': '排行榜单 / 上周恶人战功榜',
    },
    {
        'id': '上周浩气战功榜',
        'group': '排行榜单',
        'command': '上周浩气战功榜',
        'command_tpl': '上周浩气战功榜 [服务器]',
        'desc': '排行榜单 / 上周浩气战功榜',
    },
    {
        'id': '赛季恶人战功榜',
        'group': '排行榜单',
        'command': '赛季恶人战功榜',
        'command_tpl': '赛季恶人战功榜 [服务器]',
        'desc': '排行榜单 / 赛季恶人战功榜',
    },
    {
        'id': '赛季浩气战功榜',
        'group': '排行榜单',
        'command': '赛季浩气战功榜',
        'command_tpl': '赛季浩气战功榜 [服务器]',
        'desc': '排行榜单 / 赛季浩气战功榜',
    },
    {
        'id': '个人排行',
        'group': '排行榜单',
        'command': '个人排行',
        'command_tpl': '个人排行 [服务器|全服]',
        'desc': '排行榜单 / 个人排行',
    },
    {
        'id': '名士排行',
        'group': '排行榜单',
        'command': '名士排行',
        'command_tpl': '名士排行 [服务器]',
        'desc': '排行榜单 / 名士排行',
    },
    {
        'id': '江湖排行',
        'group': '排行榜单',
        'command': '江湖排行',
        'command_tpl': '江湖排行 [服务器]',
        'desc': '排行榜单 / 江湖排行',
    },
    {
        'id': '兵甲排行',
        'group': '排行榜单',
        'command': '兵甲排行',
        'command_tpl': '兵甲排行 [服务器]',
        'desc': '排行榜单 / 兵甲排行',
    },
    {
        'id': '名师排行',
        'group': '排行榜单',
        'command': '名师排行',
        'command_tpl': '名师排行 [服务器]',
        'desc': '排行榜单 / 名师排行',
    },
    {
        'id': '薪火排行',
        'group': '排行榜单',
        'command': '薪火排行',
        'command_tpl': '薪火排行 [服务器]',
        'desc': '排行榜单 / 薪火排行',
    },
    {
        'id': '家园排行',
        'group': '排行榜单',
        'command': '家园排行',
        'command_tpl': '家园排行 [服务器]',
        'desc': '排行榜单 / 家园排行',
    },
    {
        'id': '恶人后勤排行',
        'group': '排行榜单',
        'command': '恶人后勤排行',
        'command_tpl': '恶人后勤排行 [服务器]',
        'desc': '排行榜单 / 恶人后勤排行',
    },
    {
        'id': '浩气后勤排行',
        'group': '排行榜单',
        'command': '浩气后勤排行',
        'command_tpl': '浩气后勤排行 [服务器]',
        'desc': '排行榜单 / 浩气后勤排行',
    },
    {
        'id': '恶人英雄排行',
        'group': '排行榜单',
        'command': '恶人英雄排行',
        'command_tpl': '恶人英雄排行 [服务器]',
        'desc': '排行榜单 / 恶人英雄排行',
    },
    {
        'id': '浩气英雄排行',
        'group': '排行榜单',
        'command': '浩气英雄排行',
        'command_tpl': '浩气英雄排行 [服务器]',
        'desc': '排行榜单 / 浩气英雄排行',
    },
    {
        'id': '帮会排行',
        'group': '排行榜单',
        'command': '帮会排行',
        'command_tpl': '帮会排行 [服务器|全服]',
        'desc': '排行榜单 / 帮会排行',
    },
    {
        'id': '浩气神兵排行',
        'group': '排行榜单',
        'command': '浩气神兵排行',
        'command_tpl': '浩气神兵排行 [服务器]',
        'desc': '排行榜单 / 浩气神兵排行',
    },
    {
        'id': '恶人神兵排行',
        'group': '排行榜单',
        'command': '恶人神兵排行',
        'command_tpl': '恶人神兵排行 [服务器]',
        'desc': '排行榜单 / 恶人神兵排行',
    },
    {
        'id': '浩气爱心排行',
        'group': '排行榜单',
        'command': '浩气爱心排行',
        'command_tpl': '浩气爱心排行 [服务器]',
        'desc': '排行榜单 / 浩气爱心排行',
    },
    {
        'id': '恶人爱心排行',
        'group': '排行榜单',
        'command': '恶人爱心排行',
        'command_tpl': '恶人爱心排行 [服务器]',
        'desc': '排行榜单 / 恶人爱心排行',
    },
    {
        'id': '功能',
        'group': '帮助设置',
        'command': '功能',
        'command_tpl': '功能',
        'desc': '帮助设置 / 功能',
    },
    {
        'id': '认领',
        'group': '帮助设置',
        'command': '认领',
        'command_tpl': '认领 [名称]',
        'desc': '帮助设置 / 认领',
    },
    {
        'id': '绑定',
        'group': '帮助设置',
        'command': '绑定',
        'command_tpl': '绑定 [区服]',
        'desc': '帮助设置 / 绑定',
    },
    {
        'id': 'Token',
        'group': '帮助设置',
        'command': '接口令牌',
        'command_tpl': '私聊 {command} [UMO] [密钥]',
        'desc': '帮助设置 / 接口令牌，仅私聊配置群聊会话',
    },
    {
        'id': '推送令牌',
        'group': '帮助设置',
        'command': '推送令牌',
        'command_tpl': '私聊 {command} [UMO] [密钥]',
        'desc': '帮助设置 / 推送令牌，仅私聊配置群聊会话',
    },
    {
        'id': '推栏',
        'group': '帮助设置',
        'command': '推栏',
        'command_tpl': '私聊 {command} [UMO] [标识]',
        'desc': '帮助设置 / 推栏，仅私聊配置群聊会话',
    },
    {
        'id': '查询令牌',
        'group': '帮助设置',
        'command': '查询接口令牌',
        'command_tpl': '查询接口令牌',
        'desc': '帮助设置 / 查询接口令牌',
    },
    {
        'id': '查询推送令牌',
        'group': '帮助设置',
        'command': '查询推送令牌',
        'command_tpl': '查询推送令牌',
        'desc': '帮助设置 / 查询推送令牌',
    },
    {
        'id': '打开',
        'group': '帮助设置',
        'command': '打开',
        'command_tpl': '打开 [类型]',
        'desc': '帮助设置 / 打开',
    },
    {
        'id': '关闭',
        'group': '帮助设置',
        'command': '关闭',
        'command_tpl': '关闭 [类型]',
        'desc': '帮助设置 / 关闭',
    },
    {
        'id': '通知管理',
        'group': '帮助设置',
        'command': '通知管理',
        'command_tpl': '通知管理',
        'desc': '帮助设置 / 通知管理',
    },
    {
        'id': '授权管理',
        'group': '帮助设置',
        'command': '授权管理',
        'command_tpl': '授权管理 [@成员]',
        'desc': '帮助设置 / 授权管理',
    },
    {
        'id': '查看管理',
        'group': '帮助设置',
        'command': '查看管理',
        'command_tpl': '查看管理',
        'desc': '帮助设置 / 查看管理',
    },
    {
        'id': '删除管理',
        'group': '帮助设置',
        'command': '删除管理',
        'command_tpl': '删除管理 [序号]',
        'desc': '帮助设置 / 删除管理',
    },
    {
        'id': '张嘴',
        'group': '帮助设置',
        'command': '张嘴',
        'command_tpl': '张嘴',
        'desc': '帮助设置 / 张嘴',
    },
    {
        'id': '闭嘴',
        'group': '帮助设置',
        'command': '闭嘴',
        'command_tpl': '闭嘴 [小时数]',
        'desc': '帮助设置 / 闭嘴',
    },
]

DEFAULT_COMMANDS = {row['id']: row for row in DEFAULT_COMMAND_ROWS}


from copy import deepcopy
import re


def _clone(catalog: dict) -> dict:
    return deepcopy(catalog)


def apply_command_overrides(
    overrides: dict[str, str] | None,
    aliases: dict[str, str | list[str]] | None = None,
) -> dict:
    catalog = _clone(DEFAULT_COMMANDS)
    for command_id, name in (overrides or {}).items():
        catalog, error = set_command_name(catalog, command_id, name)
        if error:
            logger.warning("命令改名未生效：%s -> %s（%s）", command_id, name, error)
            continue
    for command_id, raw in (aliases or {}).items():
        catalog, error = set_command_aliases(catalog, command_id, raw)
        if error:
            logger.warning("命令别名未生效：%s -> %s（%s）", command_id, raw, error)
            continue
    return catalog


def _used_triggers(catalog: dict, skip_id: str = "") -> dict[str, str]:
    used: dict[str, str] = {}
    for command_id, row in catalog.items():
        if command_id == skip_id:
            continue
        used[str(row.get("command") or command_id)] = command_id
        for alias in row.get("aliases") or []:
            used[str(alias)] = command_id
    return used


def command_collision(catalog: dict, command_id: str, name: str) -> str:
    name = (name or "").strip()
    if not name:
        return "命令不能为空"
    if any(char.isspace() for char in name):
        return "命令不能包含空格"
    if not catalog.get(command_id):
        return "未知命令"
    owner = _used_triggers(catalog, skip_id=command_id).get(name)
    if owner:
        return f"命令已被「{owner}」占用"
    return ""


def set_command_name(catalog: dict, command_id: str, name: str) -> tuple[dict, str]:
    catalog = _clone(catalog)
    error = command_collision(catalog, command_id, name)
    if error:
        return catalog, error
    catalog[command_id]["command"] = name.strip()
    return catalog, ""


def set_command_aliases(
    catalog: dict,
    command_id: str,
    raw: str | list[str] | None,
) -> tuple[dict, str]:
    catalog = _clone(catalog)
    if not catalog.get(command_id):
        return catalog, "未知命令"
    primary = str(catalog[command_id].get("command") or command_id)
    used = _used_triggers(catalog, skip_id=command_id)
    aliases: list[str] = []
    for word in parse_aliases(raw):
        if word == primary:
            continue
        owner = used.get(word)
        if owner:
            return catalog, f"别名已被「{owner}」占用"
        aliases.append(word)
    catalog[command_id]["aliases"] = aliases
    return catalog, ""


# WebUI 描述列使用 JX3API 官方 OpenAPI 描述；插件自有管理命令使用功能说明。
HELP_EXCLUDED_COMMAND_IDS = {"打开", "关闭"}
WEB_COMMAND_DESCRIPTIONS = {
    "日常": "查询当日或指定偏移天数的日常活动",
    "日常预测": "查询未来 15 天的日常活动安排",
    "开服": "查询服务器开服状态；不指定服务器时返回全部服务器",
    "科举": "按题目关键词搜索科举答案",
    "小药": "指定心法则返回该心法的小吃小药，否则返回全部",
    "金价": "查询各交易平台金币价格，可指定服务器和条数",
    "物价": "按外观名称查询各区或指定服务器的历史成交价",
    "外观搜索": "按名称搜索外观及其别名信息",
    "交易行": "查询外观在交易行的历史成交价格",
    "万宝楼": "按角色编号查询万宝楼账号详情",
    "花价": "查询各地图鲜花行情",
    "阵营拍卖": "查询阵营拍卖记录，可按物品名称筛选",
    "配方": "查询成品配方的材料与成本",
    "配装": "按心法和玩法查询推荐配装",
    "宏": "按心法查询可用宏配置",
    "技能": "按心法取推栏各分类下的招式技能",
    "奇穴": "按心法查询各等级奇穴配置",
    "阵眼": "按心法查询阵眼效果与说明",
    "沙盘": "查询阵营据点归属、帮会和防守情况",
    "技改": "查询最近的武学调整公告",
    "骚话": "从骚话库随机取一条",
    "聊天": "分页查询指定角色的聊天记录",
    "掉落": "按物品名模糊匹配掉落记录，时间倒序；指定服查单服，不指定查全服",
    "烟花": "角色作为送花人或收花人的烟花记录，时间倒序",
    "查询": "查询角色奇遇与成就概况",
    "汇总": "汇总指定天数内各奇遇的触发情况",
    "近期": "某服最近触发的奇遇事件，时间倒序",
    "统计": "某奇遇最近的触发记录，时间倒序；指定服查单服，不指定查全服",
    "攻略": "返回魔盒奇遇页链接",
    "属性": "装备属性面板与装备档案（图片）",
    "装备": "按心法与配装类型查指定那一套装备（图片）",
    "马场": "查询马场预告以及赤兔、的卢出世情况",
    "刷马": "查询各地图下一匹马驹的预计出世时间",
    "的卢拍卖": "查询的卢拍卖记录",
    "赤兔": "查询当日赤兔记录",
    "本周赤兔": "查询本周各服务器赤兔到达地图",
    "角色": "查询角色名片与基础信息",
    "名片": "查询角色名片",
    "全部名片": "查询角色历史名片列表",
    "随机名片": "按门派和体型随机查询一张名片",
    "精耐": "查询角色百战配置与技能",
    "成就": "按角色查询成就完成状态",
    "资历": "按分类查询角色资历与完成度",
    "资历分布": "查询角色资历分布和完成度",
    "战绩": "角色竞技场名片、各模式战绩表现、历史对战，指定模式时附趋势",
    "名剑排行": "按模式查询名剑排行，默认前 50 名，最多 100 名",
    "名剑统计": "某比赛模式下各门派的竞技场周统计",
    "跨服名剑榜": "按 2V2、3V3 或 5V5 查询跨服名剑赛季榜",
    "武林争霸赛": "按阵营查询帮会争霸赛季榜",
    "捕快荣誉榜": "查询捕快荣誉排行榜",
    "江湖浪客榜": "查询江湖浪客排行榜",
    "决斗挑战榜": "按公开或私密类型查询决斗挑战榜",
    "资历排行": "按服务器和门派查询资历排行",
    "名士排行": "指定服查该服该榜单，否则查全服该榜单",
    "江湖排行": "指定服查该服该榜单，否则查全服该榜单",
    "兵甲排行": "指定服查该服该榜单，否则查全服该榜单",
    "名师排行": "指定服查该服该榜单，否则查全服该榜单",
    "恶人后勤排行": "指定服查该服该榜单，否则查全服该榜单",
    "浩气后勤排行": "指定服查该服该榜单，否则查全服该榜单",
    "恶人英雄排行": "指定服查该服该榜单，否则查全服该榜单",
    "浩气英雄排行": "指定服查该服该榜单，否则查全服该榜单",
    "薪火排行": "指定服查该服该榜单，否则查全服该榜单",
    "家园排行": "指定服查该服该榜单，否则查全服该榜单",
    "个人排行": "12 个个人榜：名士、老江湖、兵甲藏家、名师、薪火、家园、恶人/浩气后勤、恶人/浩气英雄、本周恶人/浩气",
    "帮会排行": "10 个帮会榜：神兵宝甲、爱心帮会、本周/上周/赛季恶人·浩气",
    "绝境战场": "先选榜单再查，可选值见菜单",
    "据点贡献": "先选据点再查，可选值见菜单",
    "江湖榜": "江湖浪客榜 / 捕快荣誉榜",
    "跨服名剑": "先选赛制再查，可选值见菜单",
    "武林争霸": "先选阵营再查，可选值见菜单",
    "决斗挑战": "先选榜单再查，可选值见菜单",
    "本周恶人战功榜": "指定服查该服该榜单，否则查全服该榜单",
    "本周浩气战功榜": "指定服查该服该榜单，否则查全服该榜单",
    "上周恶人战功榜": "指定服查该服该榜单，否则查全服该榜单",
    "上周浩气战功榜": "指定服查该服该榜单，否则查全服该榜单",
    "赛季恶人战功榜": "指定服查该服该榜单，否则查全服该榜单",
    "赛季浩气战功榜": "指定服查该服该榜单，否则查全服该榜单",
    "浩气神兵排行": "指定服查该服该榜单，否则查全服该榜单",
    "恶人神兵排行": "指定服查该服该榜单，否则查全服该榜单",
    "浩气爱心排行": "指定服查该服该榜单，否则查全服该榜单",
    "恶人爱心排行": "指定服查该服该榜单，否则查全服该榜单",
    "排行榜": "总入口：8 类榜单；榜单名也可直接输入",
    "战功榜": "总入口：6 个战功榜",
    "百战": "查询本周百战首领与特殊效果",
    "副本掉落": "按副本名称与难度查询首领列表及完整掉落清单",
    "模拟黑本": "按副本名称或难度简称模拟各首领的一次团本掉落",
    "试炼翻牌": "按试炼层数或翻牌次数模拟试炼之地五选一翻牌奖励",
    "楚天社": "查询楚天社接下来的活动排期",
    "云从社": "查询云从社接下来的活动排期",
    "披风会": "查询披风会接下来的活动排期",
    "穹野卫": "查询穹野卫接下来的活动排期",
    "统战": "查询各服务器统战频道信息",
    "诛恶": "查询诛恶刷新记录",
    "帮战": "查询最近帮战记录与战况",
    "招募": "按副本或关键字查询团队招募",
    "团长": "按团长查询团队招募",
    "团牌": "按团牌内容查询团队招募",
    "拜师": "按服务器或关键字查询拜师列表",
    "收徒": "按服务器或关键字查询收徒列表",
    "功能": "查看自主查询命令帮助图",
    "认领": "在私聊认领本插件的管理身份",
    "绑定": "为当前群聊绑定默认区服",
    "查询令牌": "校验接口令牌是否可用",
    "推送令牌": "为指定群聊会话配置 JX3API 推送令牌，仅私聊可用",
    "查询推送令牌": "查看推送令牌配置与连接状态",
    "授权管理": "授权被 @ 的成员管理本会话通知",
    "查看管理": "查看本会话认领人与授权管理员",
    "删除管理": "按序号移除本会话授权管理员",
    "张嘴": "恢复机器人主动发言",
    "闭嘴": "暂停机器人主动发言，默认 1 小时，可指定 1-168 小时",
    "通知管理": "查看和管理本会话主动推送事件",
    "打开": "开启指定事件的主动推送",
    "关闭": "关闭指定事件的主动推送",
    "Token": "为指定群聊会话配置 JX3API 接口令牌，仅私聊可用",
    "推栏": "为指定群聊会话配置推栏标识，仅私聊可用",
    "新闻": "查询最新官方资讯",
    "维护": "标题含“版本更新”的公告，最新在前",
    "答案之书": "随机返回一条答案和鼓励语",
    "舔狗语录": "随机返回一条舔狗语录",
    "喝什么": "随机推荐 2 至 4 种饮品",
    "吃什么": "随机推荐 2 至 4 种食物",
    "渣男语录": "随机返回一条渣男语录",
}


def resolve_command(catalog: dict, trigger: str) -> str | None:
    trigger = (trigger or "").strip()
    if not trigger:
        return None
    for command_id, row in catalog.items():
        if str(row.get("command") or "") == trigger or trigger in (row.get("aliases") or []):
            return command_id
    return None


def _command_similarity(left: str, right: str) -> float:
    left = (left or "").strip()
    right = (right or "").strip()
    if not left or not right:
        return 0.0
    if any(category(ch)[0] in {"P", "S"} for ch in left):
        return 0.0
    if len(left) == 1 or len(right) == 1:
        return 0.0
    if left == right:
        return 1.0
    base = SequenceMatcher(None, left, right).ratio()
    if abs(len(left) - len(right)) == 1:
        shorter = left if len(left) < len(right) else right
        longer = right if len(right) > len(left) else left
        for index in range(len(longer)):
            if longer[:index] + longer[index + 1:] == shorter:
                return max(base, 0.86)
    if len(left) == len(right):
        diff = sum(1 for a, b in zip(left, right) if a != b)
        if diff == 1:
            return max(base, 0.90)
    if right.startswith(left) and len(right) > 2:
        return max(base, 0.66)
    if len(right) == 1:
        return 0.0
    return base


def suggest_command(catalog: dict | None, trigger: str) -> str | None:
    catalog = catalog or DEFAULT_COMMANDS
    trigger = (trigger or "").strip()
    if not trigger:
        return None
    if len(trigger) == 1:
        return None
    candidates = []
    for command_id, row in catalog.items():
        name = str(row.get("command") or "")
        if not name:
            continue
        usage_head = str(row.get("command_tpl") or name).split("|")[0].strip()
        if "[" not in usage_head:
            continue
        score = _command_similarity(trigger, name)
        if score > 0:
            candidates.append((score, name, command_id))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], len(item[1])))
    best = candidates[0]
    if best[0] < 0.7:
        return None
    second = candidates[1] if len(candidates) > 1 else (0.0, "", "")
    if best[0] - second[0] < 0.08:
        return None
    return best[2]


def _replace_command_text(text: str, old: str, new: str) -> str:
    if not text:
        return text
    if "{command}" in text:
        return text.replace("{command}", new)
    return re.sub(rf"(?<!\S){re.escape(old)}(?!\S)", new, text)


def _web_description(item: dict, row: dict, old: str, new: str) -> str:
    desc = WEB_COMMAND_DESCRIPTIONS.get(item["id"], "")
    if desc:
        return desc
    desc = str(row.get("desc") or "")
    if not desc or desc == f"{item['group']} / {item['id']}":
        return _replace_command_text(str(item.get("command_tpl") or item["id"]), old, new)
    return _replace_command_text(desc, old, new)


def help_rows(
    catalog: dict | None = None,
    *,
    exclude_groups: set[str] | None = None,
    exclude_ids: set[str] | None = None,
) -> list[dict]:
    catalog = catalog or DEFAULT_COMMANDS
    from .session_policy import NEED_TICKET, NEED_TOKEN
    group_order = []
    for item in DEFAULT_COMMAND_ROWS:
        if item["group"] not in group_order:
            group_order.append(item["group"])
    ordered = sorted(DEFAULT_COMMAND_ROWS, key=lambda item: (group_order.index(item["group"]), DEFAULT_COMMAND_ROWS.index(item)))
    rows = []
    for item in ordered:
        if exclude_groups and item["group"] in exclude_groups:
            continue
        if exclude_ids and item["id"] in exclude_ids:
            continue
        row = catalog.get(item["id"], item)
        old = item["command"]
        new = str(row.get("command") or old)
        rows.append({
            "id": item["id"],
            "group": item["group"],
            "word": new,
            "command": _replace_command_text(item["command_tpl"], old, new),
            "web_desc": _web_description(item, row, old, new),
            "fee": (
                "token_ticket"
                if item["id"] in NEED_TICKET and item["id"] in NEED_TOKEN
                else "token" if item["id"] in NEED_TOKEN
                else ""
            ),
        })
    return rows


def public_command_rows(catalog: dict | None = None) -> list[dict]:
    catalog = catalog or DEFAULT_COMMANDS
    group_order = []
    for item in DEFAULT_COMMAND_ROWS:
        if item["group"] not in group_order:
            group_order.append(item["group"])
    ordered = sorted(
        DEFAULT_COMMAND_ROWS,
        key=lambda item: (group_order.index(item["group"]), DEFAULT_COMMAND_ROWS.index(item)),
    )
    rows = []
    for item in ordered:
        row = catalog.get(item["id"], item)
        old = item["command"]
        new = str(row.get("command") or old)
        desc = WEB_COMMAND_DESCRIPTIONS.get(item["id"], "")
        desc = desc or _web_description(item, row, old, new)
        rows.append({
            "id": item["id"],
            "group": item["group"],
            "command": new,
            "aliases": list(row.get("aliases") or []),
            "params": _replace_command_text(item["command_tpl"], old, new),
            "desc": desc,
        })
    return rows


def command_usage(command_id: str, catalog: dict | None = None) -> str:
    catalog = catalog or DEFAULT_COMMANDS
    row = (catalog.get(command_id) or DEFAULT_COMMANDS.get(command_id) or {})
    tpl = str(row.get("command_tpl") or row.get("command") or command_id)
    default_row = DEFAULT_COMMANDS.get(command_id) or {}
    old = str(default_row.get("command") or command_id)
    name = str(row.get("command") or command_id)
    # Keep the first pattern only, drop alternate "cmd | cmd [x]" duplication.
    tpl = _replace_command_text(tpl, old, name)
    first = tpl.split("|")[0].strip()
    return first or name

