"""Compatibility command for older setup instructions. Creates empty tables only."""
from backend.app import create_app
from backend.models import init_db


def main():
    with create_app().app_context():
        init_db()
    print("資料表已初始化，不建立預設資料。請於網站註冊。")


if __name__ == "__main__":
    main()
