"""公司表。种子只在 seeded 仍为真时覆盖，手工改过的行不会被启动流程写回去。"""

from __future__ import annotations

import re

from psycopg.types.json import Jsonb

from researchlib.company_seed import ALIAS_RULES, MARKETS, PRODUCTS, SEEDS, alias_rules
from researchlib.mentions import alias_key, iter_alias_specs


def validate_rules() -> None:
    """歧义规则只能挂在种子公司上；needs 的键必须是这家公司自己的写法；正则要编译得过。"""
    by_name = {seed.name_zh: seed for seed in SEEDS}
    for name, rules in ALIAS_RULES.items():
        seed = by_name.get(name)
        if seed is None:
            raise ValueError(f"歧义规则挂在不存在的公司上：{name}")
        unknown = set(rules) - {"needs", "conflicts", "exclude"}
        if unknown:
            raise ValueError(f"{name} 的规则里有不认识的键：{'、'.join(sorted(unknown))}")
        own = {seed.name_zh, seed.name_en, seed.ticker or "", *seed.aliases}
        for alias, words in (rules.get("needs") or {}).items():
            if alias not in own:
                raise ValueError(f"{name} 的 needs 里有不是它的写法：{alias}")
            if not words:
                raise ValueError(f"{name} 的 {alias} 没有佐证词")
        for alias in rules.get("conflicts") or {}:
            if alias not in (rules.get("needs") or {}):
                raise ValueError(f"{name} 的 conflicts 里的 {alias} 没有对应的 needs")
        for pattern in rules.get("exclude") or []:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"{name} 的排除规则写错了：{pattern}（{exc}）") from exc


def validate_products() -> None:
    """产品名只能挂在种子公司上，一个名字只归一家，也不能是哪家公司的别名（别名已经算它了）。"""
    taken = {
        alias_key(text): seed.name_zh
        for seed in SEEDS
        for text in (seed.name_zh, seed.name_en, *seed.aliases)
    }
    names = {seed.name_zh for seed in SEEDS}
    for name, products in PRODUCTS.items():
        if name not in names:
            raise ValueError(f"产品名挂在不存在的公司上：{name}")
        for word in products:
            owner = taken.setdefault(alias_key(word), f"{name}的产品")
            if owner != f"{name}的产品":
                raise ValueError(f"产品名 {word} 同时属于 {owner} 和 {name}")


def validate_seed() -> None:
    seen: dict[str, str] = {}
    names: set[str] = set()
    tickers: set[str] = set()
    for seed in SEEDS:
        if seed.market not in MARKETS:
            raise ValueError(f"{seed.name_zh} 的市场无效：{seed.market}")
        if seed.name_zh in names:
            raise ValueError(f"重复的中文名：{seed.name_zh}")
        names.add(seed.name_zh)
        if seed.ticker:
            if seed.ticker in tickers:
                raise ValueError(f"重复的代码：{seed.ticker}")
            tickers.add(seed.ticker)
        company = {
            "name_zh": seed.name_zh,
            "name_en": seed.name_en,
            "ticker": seed.ticker,
            "aliases": seed.aliases,
        }
        for text, _casefold in iter_alias_specs(company):
            key = alias_key(text)
            owner = seen.get(key)
            if owner is not None and owner != seed.name_zh:
                raise ValueError(f"别名 {text} 同时属于 {owner} 和 {seed.name_zh}")
            seen[key] = seed.name_zh
    validate_rules()
    validate_products()


def _adopt(conn, seed) -> None:
    """问库里问到时先添的公司（asked_at），后来写进了种子：同一行接着用。名字和代码都不许重，重了应用起不来。"""
    rows = conn.execute(
        "SELECT id, asked_at IS NOT NULL AS asked FROM companies"
        " WHERE name_zh = %(name)s OR (asked_at IS NOT NULL AND ticker = ANY(%(codes)s))"
        " ORDER BY (name_zh = %(name)s) DESC",
        {"name": seed.name_zh, "codes": [seed.ticker, f"{seed.ticker}.US"] if seed.ticker else []},
    ).fetchall()
    for row in rows[1:]:
        conn.execute("UPDATE companies SET ticker = NULL WHERE id = %s", (row["id"],))
    if rows and rows[0]["asked"]:
        conn.execute(
            "UPDATE companies SET name_zh = %s, seeded = true, asked_at = NULL WHERE id = %s",
            (seed.name_zh, rows[0]["id"]),
        )


def seed_companies(conn) -> int:
    validate_seed()
    for seed in SEEDS:
        _adopt(conn, seed)
        conn.execute(
            """
            INSERT INTO companies (ticker, name_zh, name_en, market, aliases, alias_rules, seeded)
            VALUES (%(ticker)s, %(name_zh)s, %(name_en)s, %(market)s, %(aliases)s, %(rules)s, true)
            ON CONFLICT (name_zh) DO UPDATE SET
              ticker = EXCLUDED.ticker,
              name_en = EXCLUDED.name_en,
              market = EXCLUDED.market,
              aliases = EXCLUDED.aliases,
              alias_rules = EXCLUDED.alias_rules,
              seeded = true
            WHERE companies.seeded = true
            """,
            {
                "ticker": seed.ticker,
                "name_zh": seed.name_zh,
                "name_en": seed.name_en,
                "market": seed.market,
                "aliases": list(seed.aliases),
                "rules": Jsonb(alias_rules(seed.name_zh)),
            },
        )
    return len(SEEDS)
