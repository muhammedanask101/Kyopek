from __future__ import annotations

import json
import sys
import types
from dataclasses import dataclass, field
from typing import Any, Dict, get_type_hints


def install_runtime_shims() -> None:
    _install_fastapi_stub()
    _install_slowapi_stub()
    _install_pydantic_stub()
    _install_pymongo_stub()
    _install_bcrypt_stub()


def _install_fastapi_stub() -> None:
    if "fastapi" in sys.modules:
        return

    fastapi = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code: int = 500, detail: str = "") -> None:
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    @dataclass
    class Response:
        content: Any = ""
        media_type: str | None = None
        status_code: int = 200
        headers: Dict[str, str] = field(default_factory=dict)

        def set_cookie(self, key: str, value: str, **kwargs: Any) -> None:
            self.headers["set-cookie"] = f"{key}={value}; Path=/"

        def delete_cookie(self, key: str, **kwargs: Any) -> None:
            self.headers["set-cookie"] = f"{key}=; Path=/"

    class APIRouter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.routes: list[tuple[str, str, Any]] = []

        def _decorator(self, method: str, path: str, *args: Any, **kwargs: Any):
            def wrapper(fn: Any) -> Any:
                self.routes.append((method, path, fn))
                return fn

            return wrapper

        def get(self, path: str, *args: Any, **kwargs: Any):
            return self._decorator("GET", path, *args, **kwargs)

        def post(self, path: str, *args: Any, **kwargs: Any):
            return self._decorator("POST", path, *args, **kwargs)

        def put(self, path: str, *args: Any, **kwargs: Any):
            return self._decorator("PUT", path, *args, **kwargs)

        def delete(self, path: str, *args: Any, **kwargs: Any):
            return self._decorator("DELETE", path, *args, **kwargs)

    class FastAPI:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.state = types.SimpleNamespace()
            self.routers: list[Any] = []
            self.dependency_overrides: dict[Any, Any] = {}

        def add_middleware(self, *args: Any, **kwargs: Any) -> None:
            return None

        def include_router(self, router: Any) -> None:
            self.routers.append(router)

        def exception_handler(self, *args: Any, **kwargs: Any):
            return lambda fn: fn

        def get(self, *args: Any, **kwargs: Any):
            return lambda fn: fn

    fastapi.APIRouter = APIRouter
    fastapi.Cookie = lambda default=None, **kwargs: default
    fastapi.Depends = lambda dependency=None: dependency
    fastapi.FastAPI = FastAPI
    fastapi.Form = lambda default="", **kwargs: default
    fastapi.Header = lambda default=None, **kwargs: default
    fastapi.HTTPException = HTTPException
    fastapi.Query = lambda default=None, **kwargs: default
    fastapi.Request = object
    fastapi.Response = Response
    fastapi.status = types.SimpleNamespace(
        HTTP_400_BAD_REQUEST=400,
        HTTP_401_UNAUTHORIZED=401,
        HTTP_402_PAYMENT_REQUIRED=402,
        HTTP_403_FORBIDDEN=403,
        HTTP_404_NOT_FOUND=404,
    )
    sys.modules["fastapi"] = fastapi

    responses = types.ModuleType("fastapi.responses")

    class JSONResponse(Response):
        def __init__(self, content: Any = None, media_type: str | None = "application/json", status_code: int = 200) -> None:
            super().__init__(content=content, media_type=media_type, status_code=status_code)

    responses.JSONResponse = JSONResponse
    sys.modules["fastapi.responses"] = responses

    middleware_cors = types.ModuleType("fastapi.middleware.cors")

    class CORSMiddleware:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            return None

    middleware_cors.CORSMiddleware = CORSMiddleware
    sys.modules["fastapi.middleware.cors"] = middleware_cors


def _install_slowapi_stub() -> None:
    if "slowapi" in sys.modules:
        return

    slowapi = types.ModuleType("slowapi")

    class Limiter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            return None

        def limit(self, *args: Any, **kwargs: Any):
            return lambda fn: fn

    slowapi.Limiter = Limiter
    sys.modules["slowapi"] = slowapi

    errors = types.ModuleType("slowapi.errors")

    class RateLimitExceeded(Exception):
        pass

    errors.RateLimitExceeded = RateLimitExceeded
    sys.modules["slowapi.errors"] = errors

    middleware = types.ModuleType("slowapi.middleware")

    class SlowAPIMiddleware:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            return None

    middleware.SlowAPIMiddleware = SlowAPIMiddleware
    sys.modules["slowapi.middleware"] = middleware

    util = types.ModuleType("slowapi.util")
    util.get_remote_address = lambda request=None: "127.0.0.1"
    sys.modules["slowapi.util"] = util


def _install_pydantic_stub() -> None:
    if "pydantic" in sys.modules:
        return

    pydantic = types.ModuleType("pydantic")

    class BaseModel:
        model_config: Dict[str, Any] = {}

        def __init__(self, **kwargs: Any) -> None:
            annotations = getattr(self.__class__, "__annotations__", {})
            try:
                resolved_annotations = get_type_hints(self.__class__)
            except Exception:
                resolved_annotations = annotations
            for key in annotations:
                default = getattr(self.__class__, key, None)
                if isinstance(default, _FieldSpec):
                    value = default.default_factory() if key not in kwargs and default.default_factory else default.default
                else:
                    value = default
                candidate = kwargs.get(key, value)
                annotation = resolved_annotations.get(key)
                if isinstance(annotation, type) and issubclass(annotation, BaseModel) and isinstance(candidate, dict):
                    candidate = annotation(**candidate)
                setattr(self, key, candidate)
            for key, value in kwargs.items():
                if key in annotations:
                    continue
                setattr(self, key, value)

        def model_dump(self, exclude_unset: bool = False) -> Dict[str, Any]:
            return dict(self.__dict__)

        def model_dump_json(self, indent: int | None = None) -> str:
            return json.dumps(self.model_dump(), default=str, indent=indent)

        @classmethod
        def model_validate(cls, value: Any):
            if isinstance(value, cls):
                return value
            if isinstance(value, dict):
                return cls(**value)
            raise TypeError(f"Cannot validate value into {cls.__name__}")

    class _FieldSpec:
        def __init__(self, default: Any = None, default_factory: Any = None, **kwargs: Any) -> None:
            self.default = default
            self.default_factory = default_factory

    def Field(default: Any = None, default_factory: Any = None, **kwargs: Any) -> Any:
        return _FieldSpec(default=default, default_factory=default_factory, **kwargs)

    pydantic.BaseModel = BaseModel
    pydantic.Field = Field
    sys.modules["pydantic"] = pydantic


def _install_pymongo_stub() -> None:
    if "pymongo" in sys.modules:
        return

    pymongo = types.ModuleType("pymongo")
    pymongo.MongoClient = object
    pymongo.ReturnDocument = types.SimpleNamespace(AFTER="after")
    sys.modules["pymongo"] = pymongo

    collection_mod = types.ModuleType("pymongo.collection")
    collection_mod.Collection = object
    sys.modules["pymongo.collection"] = collection_mod

    database_mod = types.ModuleType("pymongo.database")
    database_mod.Database = object
    sys.modules["pymongo.database"] = database_mod


def _install_bcrypt_stub() -> None:
    if "bcrypt" in sys.modules:
        return

    bcrypt = types.ModuleType("bcrypt")

    def gensalt() -> bytes:
        return b"salt"

    def hashpw(password: bytes, salt: bytes) -> bytes:
        return b"$2stub$" + password

    def checkpw(password: bytes, hashed: bytes) -> bool:
        return hashed.endswith(password)

    bcrypt.gensalt = gensalt
    bcrypt.hashpw = hashpw
    bcrypt.checkpw = checkpw
    sys.modules["bcrypt"] = bcrypt
