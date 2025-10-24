"""
E2E Encryption for MCP Tools - Proof of Concept

이 파일은 MCP에서 tool discovery 스키마와 실제 runtime 요청 처리를 분리하여
종단간 암호화를 구현하는 세 가지 패턴을 보여줍니다.

핵심 요구사항:
- Tool Discovery (tools/list): 실제 필드들(user_id, name, email, age)을 노출
- Tool Execution (tools/call): encrypted_data만 받아서 처리
"""

from __future__ import annotations

import base64
import json
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server


# ============================================================================
# 패턴 1: Low-level Server + validate_input=False (가장 직접적)
# ============================================================================


def pattern1_lowlevel_server():
    """
    Low-level Server API를 직접 사용하여 schema와 runtime을 분리합니다.

    장점:
    - 구현이 매우 간단하고 명확함
    - MCP의 기본 기능만 사용
    - 추가 의존성 없음

    단점:
    - validate_input=False로 인해 모든 검증을 직접 구현해야 함
    - 에러 핸들링을 수동으로 처리
    """
    server = Server("e2e-encryption-server-pattern1")

    # Tool Discovery: 실제 필드들을 포함한 스키마 반환
    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="query_user",
                description="사용자 정보를 조회합니다 (개방기관 API)",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "user_id": {
                            "type": "string",
                            "description": "사용자 ID",
                        },
                        "name": {
                            "type": "string",
                            "description": "이름 (민감정보)",
                        },
                        "email": {
                            "type": "string",
                            "description": "이메일 (민감정보)",
                        },
                        "age": {
                            "type": "integer",
                            "description": "나이",
                        },
                    },
                },
            )
        ]

    # Tool Execution: 실제로는 encrypted_data만 받음
    @server.call_tool(validate_input=False)  # 핵심: 기본 검증을 끔!
    async def call_tool(tool_name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        """
        실제 요청은 encrypted_data만 포함:
        {
            "encrypted_data": "base64_encoded_encrypted_json"
        }
        """
        try:
            # 1. encrypted_data 추출
            encrypted_data = arguments.get("encrypted_data")
            if not encrypted_data:
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text="Error: encrypted_data is required")],
                    isError=True,
                )

            # 2. 복호화 (여기서는 간단히 base64 디코딩만 예시)
            decrypted_json = base64.b64decode(encrypted_data).decode("utf-8")
            decrypted_params = json.loads(decrypted_json)

            # 3. 실제 필드 검증 (optional - schema에 맞게 검증)
            # jsonschema.validate(decrypted_params, tool_schema)

            # 4. 비즈니스 로직 실행
            result = await query_user_impl(
                user_id=decrypted_params.get("user_id"),
                name=decrypted_params.get("name"),
                email=decrypted_params.get("email"),
                age=decrypted_params.get("age"),
            )

            return types.CallToolResult(
                content=[types.TextContent(type="text", text=result)],
                isError=False,
            )

        except Exception as e:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=f"Error: {e}")],
                isError=True,
            )

    return server


# ============================================================================
# 패턴 2: Custom Request Handler Wrapper (미들웨어 스타일)
# ============================================================================


def pattern2_middleware():
    """
    요청 핸들러를 래핑하여 투명하게 암호화/복호화를 처리합니다.

    장점:
    - 기존 코드를 거의 수정하지 않아도 됨
    - 암호화 로직이 한 곳에 집중됨
    - 재사용 가능한 패턴

    단점:
    - 약간의 복잡도 증가
    - request handling 흐름 이해 필요
    """
    server = Server("e2e-encryption-server-pattern2")

    # Decryption wrapper
    def with_decryption(handler_func):
        """Tool call handler를 래핑하여 자동으로 복호화 수행"""

        async def wrapper(tool_name: str, arguments: dict[str, Any]):
            # encrypted_data가 있으면 복호화
            if "encrypted_data" in arguments:
                encrypted_data = arguments["encrypted_data"]
                decrypted_json = base64.b64decode(encrypted_data).decode("utf-8")
                arguments = json.loads(decrypted_json)

            # 원본 핸들러 호출
            return await handler_func(tool_name, arguments)

        return wrapper

    # Tool Discovery: 동일
    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="query_user",
                description="사용자 정보를 조회합니다",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "user_id": {"type": "string"},
                        "name": {"type": "string"},
                        "email": {"type": "string"},
                        "age": {"type": "integer"},
                    },
                },
            )
        ]

    # Tool Execution: wrapper를 통해 자동 복호화
    @server.call_tool(validate_input=False)
    @with_decryption  # 복호화 wrapper 적용!
    async def call_tool(tool_name: str, arguments: dict[str, Any]):
        """이 함수는 이미 복호화된 arguments를 받음"""
        result = await query_user_impl(**arguments)
        return [types.TextContent(type="text", text=result)]

    return server


# ============================================================================
# 패턴 3: Custom Server with Built-in E2E Support
# ============================================================================


class E2EServer(Server):
    """
    E2E 암호화를 기본 지원하는 커스텀 서버 클래스

    장점:
    - 가장 깔끔한 API
    - 여러 도구에서 재사용 가능
    - 설정 기반으로 암호화 ON/OFF 가능

    단점:
    - 초기 구현 비용이 높음
    - MCP 내부 구조에 대한 이해 필요
    """

    def __init__(self, *args, enable_e2e: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self.enable_e2e = enable_e2e

    def call_tool(self, *, validate_input: bool = True, e2e_encrypted: bool = False):
        """
        call_tool 데코레이터 확장: e2e_encrypted 옵션 추가

        Args:
            validate_input: 원본 MCP 검증 사용 여부
            e2e_encrypted: 이 툴이 E2E 암호화를 사용하는지 여부
        """

        def decorator(func):
            # E2E가 활성화되어 있으면 wrapper 적용
            if self.enable_e2e and e2e_encrypted:
                # validate_input은 자동으로 False (암호화된 데이터는 스키마 검증 불가)
                actual_validate_input = False

                async def e2e_wrapper(tool_name: str, arguments: dict[str, Any]):
                    # 복호화 로직
                    if "encrypted_data" in arguments:
                        encrypted_data = arguments["encrypted_data"]
                        decrypted_json = base64.b64decode(encrypted_data).decode("utf-8")
                        arguments = json.loads(decrypted_json)

                    # 원본 함수 호출
                    return await func(tool_name, arguments)

                # 기존 call_tool 데코레이터 호출
                return super(E2EServer, self).call_tool(validate_input=actual_validate_input)(e2e_wrapper)
            else:
                # E2E 비활성화 시 기존 동작 유지
                return super(E2EServer, self).call_tool(validate_input=validate_input)(func)

        return decorator


def pattern3_custom_server():
    """패턴 3 사용 예시"""
    server = E2EServer("e2e-encryption-server-pattern3", enable_e2e=True)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="query_user",
                description="사용자 정보를 조회합니다",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "user_id": {"type": "string"},
                        "name": {"type": "string"},
                        "email": {"type": "string"},
                        "age": {"type": "integer"},
                    },
                },
            )
        ]

    # e2e_encrypted=True로 자동 복호화 활성화
    @server.call_tool(e2e_encrypted=True)
    async def call_tool(tool_name: str, arguments: dict[str, Any]):
        """이미 복호화된 arguments를 받음 - 깔끔!"""
        result = await query_user_impl(**arguments)
        return [types.TextContent(type="text", text=result)]

    return server


# ============================================================================
# Helper Functions
# ============================================================================


async def query_user_impl(
    user_id: str | None = None,
    name: str | None = None,
    email: str | None = None,
    age: int | None = None,
) -> str:
    """실제 사용자 조회 비즈니스 로직"""
    return f"User found: {user_id=}, {name=}, {email=}, {age=}"


# ============================================================================
# Usage Example
# ============================================================================


def example_client_request():
    """
    클라이언트 측 요청 예시

    1. tools/list로 스키마 확인
    2. 실제 데이터를 암호화
    3. tools/call로 encrypted_data 전송
    """
    # 클라이언트가 보내려는 실제 데이터
    actual_data = {
        "user_id": "12345",
        "name": "홍길동",
        "email": "hong@example.com",
        "age": 30,
    }

    # 암호화 (여기서는 간단히 base64로 예시)
    json_data = json.dumps(actual_data)
    encrypted_data = base64.b64encode(json_data.encode("utf-8")).decode("utf-8")

    # 실제 요청
    tool_call_request = {
        "method": "tools/call",
        "params": {
            "name": "query_user",
            "arguments": {
                "encrypted_data": encrypted_data,  # 실제로는 이것만 전송!
            },
        },
    }

    return tool_call_request


# ============================================================================
# 패턴 비교 요약
# ============================================================================

"""
┌─────────────┬──────────────────┬──────────────────┬────────────────────┐
│   패턴      │   구현 난이도    │   유지보수성     │   권장 사용처      │
├─────────────┼──────────────────┼──────────────────┼────────────────────┤
│ 패턴 1      │   ⭐ (쉬움)     │   ⭐⭐           │   간단한 POC,      │
│ Low-level   │                  │                  │   1-2개 툴만       │
├─────────────┼──────────────────┼──────────────────┼────────────────────┤
│ 패턴 2      │   ⭐⭐⭐        │   ⭐⭐⭐⭐       │   여러 툴 공통     │
│ Middleware  │                  │                  │   로직 적용        │
├─────────────┼──────────────────┼──────────────────┼────────────────────┤
│ 패턴 3      │   ⭐⭐⭐⭐⭐    │   ⭐⭐⭐⭐⭐     │   프로덕션 환경,   │
│ Custom Srv  │                  │                  │   라이브러리화     │
└─────────────┴──────────────────┴──────────────────┴────────────────────┘

핵심 포인트:
1. validate_input=False가 핵심 - 이것으로 schema와 runtime 분리
2. 모든 패턴에서 tools/list는 원본 스키마 반환
3. tools/call에서만 encrypted_data 처리
4. FastMCP도 같은 원리 (validate_input=False + custom validation)
"""


if __name__ == "__main__":
    # Example usage
    print("=" * 80)
    print("E2E Encryption Patterns for MCP Tools")
    print("=" * 80)

    # 클라이언트 요청 예시 출력
    request = example_client_request()
    print("\nClient Request Example:")
    print(json.dumps(request, indent=2, ensure_ascii=False))

    print("\n" + "=" * 80)
    print("핵심 개념:")
    print("=" * 80)
    print("✅ Tool Discovery에서는 실제 필드 스키마를 노출")
    print("✅ Tool Execution에서는 encrypted_data만 받아 처리")
    print("✅ validate_input=False로 MCP 기본 검증 우회")
    print("✅ 복호화 후 비즈니스 로직 실행")
    print("=" * 80)
