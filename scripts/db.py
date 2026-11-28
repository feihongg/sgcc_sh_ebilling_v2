"""数据库抽象层：统一 SQLite / MySQL 接口，子类只负责连接和 SQL 执行。

表结构（两种数据库一致，EAV 模式）：
- daily{user_id}: date(PRIMARY KEY), usage(REAL)           -- 每日用电量
- data{user_id}:  name(PRIMARY KEY), value(TEXT)            -- 扩展数据（月度/年度/用户信息等）
"""

import logging
import os
import re

# ── SQLite ──
import sqlite3

from const import get_db_path


def _mysql_placeholders(sql: str) -> str:
    """Convert SQLite qmark parameters to mysql-connector ``%s`` markers.

    Question marks inside quoted SQL literals are left untouched.  This keeps
    the shared DB methods parameterized for both drivers without interpolating
    user or utility-provider values into SQL text.
    """
    result: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(sql):
        char = sql[index]
        if quote is None:
            if char in ("'", '"', "`"):
                quote = char
                result.append(char)
            elif char == "?":
                result.append("%s")
            else:
                result.append(char)
        else:
            result.append(char)
            if char == "\\" and index + 1 < len(sql):
                index += 1
                result.append(sql[index])
            elif char == quote:
                # SQL escapes a quote in a literal by doubling it.
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 1
                    result.append(sql[index])
                else:
                    quote = None
        index += 1
    return "".join(result)

# ── MySQL ──（可选，仅 DB_TYPE=mysql 时导入）
try:
    import mysql.connector
    _HAS_MYSQL = True
except ImportError:
    _HAS_MYSQL = False


class DB:
    """数据库基类：定义统一数据操作接口。子类只需实现连接/执行/关闭/建表。"""

    # ── 子类需覆写的方言属性 ──
    db_type: str = "base"

    # ── 子类需实现的方法 ──

    def _connect(self):
        raise NotImplementedError

    def _execute(self, sql: str, params=()):
        """执行一条写 SQL 并 commit。"""
        raise NotImplementedError

    def _close(self):
        raise NotImplementedError

    def _create_tables(self, user_id: str) -> bool:
        raise NotImplementedError

    # ── 统一接口 ──

    def connect_user_db(self, user_id: str) -> bool:
        try:
            self._connect()
            safe_id = re.sub(r"[^A-Za-z0-9_]", "_", str(user_id)) or "unknown"
            self.table_name = f"daily{safe_id}"
            self.table_expand_name = f"data{safe_id}"
            return self._create_tables(user_id)
        except Exception as e:
            logging.error(f"[{self.db_type}] 连接/建表失败: {e}")
            return False

    def close_connect(self):
        try:
            self._close()
        except Exception:
            pass

    # ── 数据写入方法（子类共用，无需覆写） ──

    def upsert_user(self, user_id: str, username: str, user_name: str):
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_expand_name} VALUES"
            "(?, ?)",
            ("user_info", f"{user_id}|{username}|{user_name}"))

    def insert_balance_log(self, data: dict):
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_expand_name} VALUES (?, ?)",
            (
                f"balance_{data.get('date', 'latest')}",
                f"{data.get('balance', 0)}|{data.get('user_name', '')}|"
                f"{data.get('as_of', '')}|{data.get('amount_due', '')}",
            ))

    def insert_daily_data(self, data: dict):
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_name} VALUES (?, ?)",
            (data["date"], data["total_usage"]))

    def insert_monthly_data(self, data: dict):
        month_key = data.get('month') or data.get('date', '')
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_expand_name} VALUES (?, ?)",
            (
                f"month_{month_key}",
                f"{data.get('total_usage', 0)}|{data.get('total_charge', 0)}|"
                f"{data.get('valley_usage', '')}|{data.get('flat_usage', '')}|"
                f"{data.get('peak_usage', '')}|{data.get('tip_usage', '')}|"
                f"{data.get('user_name', '')}",
            ))

    def insert_yearly_data(self, data: dict):
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_expand_name} VALUES (?, ?)",
            (
                f"year_{data.get('year', '')}",
                f"{data.get('total_usage', 0)}|{data.get('total_charge', 0)}|"
                f"{data.get('user_name', '')}",
            ))

    def insert_data(self, data: dict):
        """原始每日数据写入（兼容旧调用）"""
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_name} VALUES (?, ?)",
            (data["date"], data["usage"]))

    def insert_expand_data(self, data: dict):
        """原始扩展数据写入（兼容旧调用）"""
        self._execute(
            f"INSERT OR REPLACE INTO {self.table_expand_name} VALUES (?, ?)",
            (data["name"], data["value"]))

    def cleanup_old_data(self):
        try:
            days = int(os.getenv("DATA_RETENTION_DAYS", 365))
            if self.db_type == "mysql":
                self._execute(
                    f"DELETE FROM {self.table_name} "
                    "WHERE date < (CURRENT_DATE - INTERVAL %s DAY)",
                    (days,))
            else:
                self._execute(
                    f"DELETE FROM {self.table_name} "
                    "WHERE date < date('now', ?)",
                    (f"-{days} days",))
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════
# SQLite 实现
# ═══════════════════════════════════════════════════════════

class SqliteDB(DB):
    db_type = "sqlite"

    def _connect(self):
        db_name = get_db_path()
        self._conn = sqlite3.connect(db_name)
        logging.info(f"[sqlite] 已连接 {db_name}")

    def _execute(self, sql: str, params=()):
        self._conn.execute(sql, params)
        self._conn.commit()

    def _close(self):
        if getattr(self, "_conn", None):
            self._conn.close()
            self._conn = None
            logging.info("[sqlite] 已关闭")

    def _create_tables(self, user_id: str) -> bool:
        self._conn.execute(f"""CREATE TABLE IF NOT EXISTS {self.table_name} (
            date DATE PRIMARY KEY NOT NULL,
            usage REAL NOT NULL)""")
        logging.info(f"[sqlite] 表 {self.table_name} OK")
        self._conn.execute(f"""CREATE TABLE IF NOT EXISTS {self.table_expand_name} (
            name TEXT PRIMARY KEY NOT NULL,
            value TEXT NOT NULL)""")
        self._conn.commit()
        logging.info(f"[sqlite] 表 {self.table_expand_name} OK")
        return True


# ═══════════════════════════════════════════════════════════
# MySQL 实现
# ═══════════════════════════════════════════════════════════

class MysqlDB(DB):
    db_type = "mysql"

    def _connect(self):
        if not _HAS_MYSQL:
            raise RuntimeError("mysql-connector-python 未安装")
        self._conn = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE"),
            port=int(os.getenv("MYSQL_PORT", 3306)),
        )
        if self._conn.is_connected():
            logging.info(f"[mysql] 已连接 {os.getenv('MYSQL_DATABASE')}")
        else:
            raise ConnectionError("MySQL 连接失败")

    def _execute(self, sql: str, params=()):
        # REPLACE INTO 语法替换；共享写入方法使用 SQLite 的 ? 占位符，
        # mysql-connector 则要求 %s。参数始终单独传递，绝不拼接值。
        sql = sql.replace("INSERT OR REPLACE INTO", "REPLACE INTO")
        sql = _mysql_placeholders(sql)
        cursor = self._conn.cursor()
        try:
            cursor.execute(sql, params)
            self._conn.commit()
        finally:
            cursor.close()

    def _close(self):
        if getattr(self, "_conn", None) and self._conn.is_connected():
            self._conn.close()
            self._conn = None
            logging.info("[mysql] 已关闭")

    def _create_tables(self, user_id: str) -> bool:
        self._execute(f"""CREATE TABLE IF NOT EXISTS `{self.table_name}` (
            `date` DATE PRIMARY KEY NOT NULL,
            `usage` REAL NOT NULL)""")
        logging.info(f"[mysql] 表 {self.table_name} OK")
        self._execute(f"""CREATE TABLE IF NOT EXISTS `{self.table_expand_name}` (
            `name` varchar(100) PRIMARY KEY NOT NULL,
            `value` TEXT NOT NULL)""")
        logging.info(f"[mysql] 表 {self.table_expand_name} OK")
        return True


# ═══════════════════════════════════════════════════════════
# 工厂函数
# ═══════════════════════════════════════════════════════════

def create_db(db_type: str) -> DB:
    """根据配置创建数据库实例。"""
    t = db_type.lower()
    if t == "mysql":
        return MysqlDB()
    return SqliteDB()

