import typing as typ
import os
import logging
import requests

class PushplusNotify(typ.NamedTuple):

    def __call__(self, user_id, balance):
        BALANCE = float(os.getenv("BALANCE", 10.0))
        logging.info(f"检查电费余额。当余额低于 {BALANCE} 元时，将发送通知")
        if balance < BALANCE :
            PUSHPLUS_TOKEN = [
                token.strip() for token in os.getenv("PUSHPLUS_TOKEN", "").split(",")
                if token.strip()
            ]
            sent = False
            for token in PUSHPLUS_TOKEN:
                title = "电费余额不足提醒"
                content = f"电费余额低于阈值（{BALANCE} 元），请及时充值。"
                try:
                    resp = requests.get(
                        "https://www.pushplus.plus/send",
                        params={"token": token, "title": title, "content": content},
                        timeout=15,
                    )
                    sent = sent or resp.status_code == 200
                except Exception as exc:
                    logging.warning(f"PushPlus 通知失败: {type(exc).__name__}")
            return sent
        return False

class UrlPushNotify(typ.NamedTuple):

    def __call__(self, user_id, balance):
        BALANCE = float(os.getenv("BALANCE", 10.0))
        logging.info(f"检查电费余额。当余额低于 {BALANCE} 元时，将发送通知")
        if balance < BALANCE :
            url = os.getenv("PUSH_URL")
            full_url = f"{url}"
            try:
                resp = requests.post(
                    full_url,
                    json={"user_id": user_id, "balance": balance},
                    timeout=15,
                )
                logging.info(
                    f"余额低于 {BALANCE} 元，通知服务已返回 HTTP {resp.status_code}"
                )
                return resp.status_code == 200
            except Exception as exc:
                logging.warning(f"URL Push 通知失败: {type(exc).__name__}")
                return False
        return False

