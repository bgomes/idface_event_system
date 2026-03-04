import time
import requests

class IDFaceClient:
    def __init__(self, base_url: str, login: str, password: str, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.login_user = login
        self.login_pass = password
        self.timeout = timeout
        self.session = None

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def login(self) -> str:
        r = requests.post(
            self._url("/login.fcgi"),
            json={"login": self.login_user, "password": self.login_pass},
            timeout=self.timeout,
        )
        r.raise_for_status()
        self.session = r.json()["session"]
        return self.session

    def ensure_session(self):
        if not self.session:
            self.login()

    def load_user_id_by_registration(self, registration: str):
        self.ensure_session()
        payload = {
            "object": "users",
            "fields": ["id", "registration", "name"],
            "where": {"users": {"registration": registration}},
            "limit": 1,
        }
        r = requests.post(
            self._url("/load_objects.fcgi"),
            params={"session": self.session},
            json=payload,
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        users = data.get("users") or []
        return int(users[0]["id"]) if users else None

    def create_user(self, registration: str, name: str, password: str = "") -> int:
        self.ensure_session()
        payload = {"object": "users", "values": [{"registration": registration, "name": name, "password": password}]}
        r = requests.post(self._url("/create_objects.fcgi"), params={"session": self.session}, json=payload, timeout=self.timeout)
        r.raise_for_status()
        return int(r.json()["ids"][0])

    def update_user_name_by_registration(self, registration: str, name: str) -> int:
        self.ensure_session()
        payload = {"object": "users", "values": {"name": name}, "where": {"users": {"registration": registration}}}
        r = requests.post(self._url("/modify_objects.fcgi"), params={"session": self.session}, json=payload, timeout=self.timeout)
        r.raise_for_status()
        return int(r.json().get("changes", 0))

    def ensure_user(self, registration: str, name: str) -> int:
        user_id = self.load_user_id_by_registration(registration)
        if user_id is None:
            user_id = self.create_user(registration=registration, name=name)
        else:
            self.update_user_name_by_registration(registration=registration, name=name)
        return user_id

    def set_user_image(self, user_id: int, image_bytes: bytes, match: int = 0) -> dict:
        self.ensure_session()
        ts = int(time.time())
        r = requests.post(
            self._url("/user_set_image.fcgi"),
            params={"user_id": user_id, "timestamp": ts, "match": match, "session": self.session},
            data=image_bytes,
            headers={"Content-Type": "application/octet-stream"},
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()
