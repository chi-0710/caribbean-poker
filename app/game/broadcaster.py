import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from fastapi import WebSocket


class Broadcaster(ABC):
    """Abstraction over real-time message fan-out (in-memory now, Redis Pub/Sub ready)."""

    @abstractmethod
    async def connect(self, room_id: int, user_id: int, websocket: WebSocket) -> None:
        ...

    @abstractmethod
    async def disconnect(self, room_id: int, user_id: int, websocket: WebSocket) -> None:
        ...

    @abstractmethod
    async def send_to_user(self, room_id: int, user_id: int, message: dict[str, Any]) -> None:
        ...

    @abstractmethod
    async def broadcast_personalized(
        self,
        room_id: int,
        message_factory: Callable[[int], dict[str, Any]],
    ) -> None:
        ...

    @abstractmethod
    async def broadcast_all(self, room_id: int, message: dict[str, Any]) -> None:
        ...

    @abstractmethod
    def is_user_connected(self, room_id: int, user_id: int) -> bool:
        ...

    def get_room_user_ids(self, room_id: int) -> list[int]:
        return []

    def get_room_connection_count(self, room_id: int) -> int:
        return len(self.get_room_user_ids(room_id))

    def is_room_connected(self, room_id: int) -> bool:
        return bool(self.get_room_user_ids(room_id))

    def get_global_stats(self) -> dict[str, Any]:
        return {
            "total_connections": 0,
            "online_users_count": 0,
            "online_user_ids": [],
            "rooms": {},
        }

    async def disconnect_user_in_room(
        self,
        room_id: int,
        user_id: int,
        code: int = 4003,
        reason: str = "Kicked by admin",
    ) -> int:
        return 0

    async def disconnect_user_everywhere(
        self,
        user_id: int,
        code: int = 4003,
        reason: str = "Disconnected by admin",
    ) -> int:
        return 0

    async def disconnect_room(
        self,
        room_id: int,
        code: int = 4004,
        reason: str = "Room closed",
    ) -> int:
        return 0

    async def send_batch(self, room_id: int, messages: dict[int, dict[str, Any]]) -> None:
        for uid, msg in messages.items():
            await self.send_to_user(room_id, uid, msg)


class InMemoryBroadcaster(Broadcaster):
    def __init__(self, send_timeout: float = 5.0) -> None:
        # room_id -> user_id -> set[WebSocket]
        self._connections: dict[int, dict[int, set[WebSocket]]] = {}
        self.send_timeout = send_timeout

    async def connect(self, room_id: int, user_id: int, websocket: WebSocket) -> None:
        room_conns = self._connections.setdefault(room_id, {})
        user_conns = room_conns.setdefault(user_id, set())
        user_conns.add(websocket)

    async def disconnect(self, room_id: int, user_id: int, websocket: WebSocket) -> None:
        room_conns = self._connections.get(room_id)
        if not room_conns:
            return
        user_conns = room_conns.get(user_id)
        if not user_conns:
            return
        user_conns.discard(websocket)
        if not user_conns:
            room_conns.pop(user_id, None)
        if not room_conns:
            self._connections.pop(room_id, None)

    async def _send_single_socket(
        self,
        room_id: int,
        user_id: int,
        ws: WebSocket,
        message: dict[str, Any],
    ) -> None:
        try:
            await asyncio.wait_for(ws.send_json(message), timeout=self.send_timeout)
        except Exception:
            await self.disconnect(room_id, user_id, ws)

    async def _close_socket_safe(self, ws: WebSocket, code: int, reason: str) -> None:
        close_fn = getattr(ws, "close", None)
        if close_fn is None:
            return
        try:
            await asyncio.wait_for(close_fn(code=code, reason=reason), timeout=self.send_timeout)
        except Exception:
            pass

    async def send_to_user(self, room_id: int, user_id: int, message: dict[str, Any]) -> None:
        room_conns = self._connections.get(room_id, {})
        sockets = list(room_conns.get(user_id, ()))
        if not sockets:
            return
        await asyncio.gather(
            *(self._send_single_socket(room_id, user_id, ws, message) for ws in sockets)
        )

    async def send_batch(self, room_id: int, messages: dict[int, dict[str, Any]]) -> None:
        room_conns = self._connections.get(room_id, {})
        tasks = []
        for uid, msg in messages.items():
            for ws in list(room_conns.get(uid, ())):
                tasks.append(self._send_single_socket(room_id, uid, ws, msg))
        if tasks:
            await asyncio.gather(*tasks)

    async def broadcast_personalized(
        self,
        room_id: int,
        message_factory: Callable[[int], dict[str, Any]],
    ) -> None:
        user_ids = self.get_room_user_ids(room_id)
        if not user_ids:
            return
        messages = {uid: message_factory(uid) for uid in user_ids}
        await self.send_batch(room_id, messages)

    async def broadcast_all(self, room_id: int, message: dict[str, Any]) -> None:
        user_ids = self.get_room_user_ids(room_id)
        if not user_ids:
            return
        messages = {uid: message for uid in user_ids}
        await self.send_batch(room_id, messages)

    def get_room_user_ids(self, room_id: int) -> list[int]:
        return list(self._connections.get(room_id, {}).keys())

    def get_room_connection_count(self, room_id: int) -> int:
        room_conns = self._connections.get(room_id, {})
        return sum(len(sockets) for sockets in room_conns.values())

    def is_user_connected(self, room_id: int, user_id: int) -> bool:
        return bool(self._connections.get(room_id, {}).get(user_id))

    def get_global_stats(self) -> dict[str, Any]:
        total_connections = 0
        unique_users: set[int] = set()
        rooms: dict[int, dict[str, Any]] = {}

        for room_id, room_conns in self._connections.items():
            room_ws_count = 0
            room_user_ids: list[int] = []
            for uid, sockets in room_conns.items():
                if sockets:
                    room_user_ids.append(uid)
                    unique_users.add(uid)
                    room_ws_count += len(sockets)
            if room_ws_count > 0:
                total_connections += room_ws_count
                rooms[room_id] = {
                    "connections": room_ws_count,
                    "online_users": len(room_user_ids),
                    "user_ids": sorted(room_user_ids),
                }

        return {
            "total_connections": total_connections,
            "online_users_count": len(unique_users),
            "online_user_ids": sorted(unique_users),
            "rooms": rooms,
        }

    async def disconnect_user_in_room(
        self,
        room_id: int,
        user_id: int,
        code: int = 4003,
        reason: str = "Kicked by admin",
    ) -> int:
        room_conns = self._connections.get(room_id)
        if not room_conns:
            return 0
        sockets = list(room_conns.pop(user_id, ()))
        if not room_conns:
            self._connections.pop(room_id, None)
        if not sockets:
            return 0
        await asyncio.gather(
            *(self._close_socket_safe(ws, code, reason) for ws in sockets)
        )
        return len(sockets)

    async def disconnect_user_everywhere(
        self,
        user_id: int,
        code: int = 4003,
        reason: str = "Disconnected by admin",
    ) -> int:
        to_close: list[WebSocket] = []
        for room_id in list(self._connections.keys()):
            room_conns = self._connections.get(room_id)
            if not room_conns:
                continue
            sockets = room_conns.pop(user_id, None)
            if sockets:
                to_close.extend(sockets)
            if not room_conns:
                self._connections.pop(room_id, None)

        if not to_close:
            return 0
        await asyncio.gather(
            *(self._close_socket_safe(ws, code, reason) for ws in to_close)
        )
        return len(to_close)

    async def disconnect_room(
        self,
        room_id: int,
        code: int = 4004,
        reason: str = "Room closed",
    ) -> int:
        room_conns = self._connections.pop(room_id, None)
        if not room_conns:
            return 0
        to_close: list[WebSocket] = []
        for sockets in room_conns.values():
            to_close.extend(sockets)
        if not to_close:
            return 0
        await asyncio.gather(
            *(self._close_socket_safe(ws, code, reason) for ws in to_close)
        )
        return len(to_close)
