"""產生中繼 token：在 VM 上跑一次，輸出存進 server 的環境變數與 client config.ini。
不要把 token 貼到聊天或版控。"""
import secrets

if __name__ == "__main__":
    print(secrets.token_urlsafe(32))
