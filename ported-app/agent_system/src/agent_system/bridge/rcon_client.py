import asyncio
import os
import re
import struct
from typing import Tuple
from dotenv import load_dotenv

load_dotenv()

# handle minecraft color text / strip
MINECRAFT_COLOR_REGEX = re.compile(r"§[0-9a-fk-or]", re.IGNORECASE)
def strip_formatting(text: str) -> str:
    """Removes all Minecraft § color and formatting codes from a string."""
    return MINECRAFT_COLOR_REGEX.sub("", text).strip()

SERVERDATA_AUTH = 3
SERVERDATA_AUTH_RESPONSE = 2
SERVERDATA_EXECCOMMAND = 2
SERVERDATA_RESPONSE_VALUE = 0

class RconClient:
    def __init__(self, host: str | None = None, port: int | None = None, password: str | None = None):
        configured_password = password if password is not None else os.getenv("RCON_PASSWORD")
        if not configured_password:
            raise ValueError("RCON_PASSWORD must be set in the environment or .env file")

        self.host = host or os.getenv("RCON_HOST", "127.0.0.1")
        self.port = port if port is not None else int(os.getenv("RCON_PORT", "25575"))
        self.password = configured_password
        self.reader: asyncio.StreamReader = None
        self.writer: asyncio.StreamWriter = None
        self._request_id = 0

    def _next_request_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def _encode_packet(self, request_id: int, packet_type: int, payload: str) -> bytes:
        """Pack ASCII into binary RCON wire format"""
        encoded_payload = payload.encode("utf-8")
        # packet length = 4 (id) + 4 (type) + len(payload) + 2 (null terminators)
        length = 4 + 4 + len(encoded_payload) + 2
        header = struct.pack("<iii", length, request_id, packet_type)
        return header + encoded_payload + b"\x00\x00"

    async def _read_packet(self) -> Tuple[int, int, str]:
        "Read ONE packet from TCP Stream"
        raw_length = await self.reader.readexactly(4)
        length = struct.unpack("<i", raw_length)[0]

        data = await self.reader.readexactly(length)
        request_id, packet_type = struct.unpack("<ii", data[:8]) # take first 8 bytes

        payload = data[8:-2].decode("utf-8", errors="replace") # last two bytes are null terminators

        return request_id, packet_type, payload

    async def connect(self):
        """Establish TCP Connection and authentication"""
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port)

        # send auth packet
        auth_id = self._next_request_id()
        self.writer.write(self._encode_packet(auth_id, SERVERDATA_AUTH, self.password))
        await self.writer.drain()

        # wait for response:
        while True:
            resp_id, resp_type, _ = await self._read_packet()
            if resp_type == SERVERDATA_AUTH_RESPONSE:
                if resp_id == -1:
                    raise PermissionError("RCON auth failed: invalid password")
                break

    async def send_command(self, command: str) -> str:
        """Send console command and return full raw output string across RCON packets."""
        cmd_id = self._next_request_id()
        self.writer.write(self._encode_packet(cmd_id, SERVERDATA_EXECCOMMAND, command))
        await self.writer.drain()

        chunks: list[str] = []
        resp_id, _, output = await self._read_packet()
        if resp_id == cmd_id:
            chunks.append(output)

        # Drain any trailing multi-packet response chunks when output exceeds a single frame
        while len(output.encode("utf-8")) >= 4000:
            try:
                resp_id, _, output = await asyncio.wait_for(self._read_packet(), timeout=0.05)
            except asyncio.TimeoutError:
                break
            if resp_id == cmd_id and output:
                chunks.append(output)
            else:
                break

        return "".join(chunks).strip()

    async def broadcast_chat(self, message: str, color: str = "gray"):
        """
        Sends an formatted system message to all players on the server.
        Uses /tellraw for clean, un-prefixed chat delivery.
        """
        safe_message = message.replace('"', '\\"')
        cmd = f'tellraw @a {{"text":"[Agent] {safe_message}","color":"{color}"}}'
        await self.send_command(cmd)

    async def reload_script(self, target_rel_path: str) -> Tuple[bool, str]:
        """
        Reloads a script or folder relative to plugins/Skript/scripts/.
        Returns (success_flag, clean_console_output).
        """
        clean_target = target_rel_path.replace("\\", "/").strip("/")
        if clean_target.startswith("scripts/"):
            clean_target = clean_target[len("scripts/"):].strip("/")

        raw_output = await self.send_command(f"skript reload {clean_target}")
        clean_output = strip_formatting(raw_output)

        lower = clean_output.lower()
        has_success_marker = (
            "successfully reloaded" in lower
            or bool(re.search(r"loaded\s+\d+\s+scripts?", lower))
        )
        has_error_marker = "error" in lower or "encountered" in lower
        success = has_success_marker and not has_error_marker
        return success, clean_output

    async def close(self):
        """Close TCP connection"""
        if self.writer:
            self.writer.close()
            await self.writer.wait_closed()
