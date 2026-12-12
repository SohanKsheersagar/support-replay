from app import store


if __name__ == "__main__":
    store.initialize(reset=True)
    print(f"Reset demo fixtures in {store.DB_PATH}")
