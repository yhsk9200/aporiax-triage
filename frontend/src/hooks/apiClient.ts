export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export async function apiFetch<T>(
  url: string,
  init?: RequestInit,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      0,
      "네트워크 연결이 불안정합니다. 인터넷 상태를 확인한 뒤 다시 시도해 주세요.",
    );
  }

  if (!response.ok) {
    let detail: string | null = null;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string" && payload.detail) {
        detail = payload.detail;
      }
    } catch {
      // ignore non-JSON error body
    }
    if (!detail) {
      if (response.status === 429) {
        detail = "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.";
      } else if (response.status === 502 || response.status === 503) {
        detail =
          "서버가 일시적으로 응답하지 않습니다(배포 갱신 또는 일시 혼잡). 잠시 후 다시 시도해 주세요.";
      } else if (response.status === 504) {
        detail = "서버 응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.";
      } else if (response.status >= 500) {
        detail = "서버 내부 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.";
      } else {
        detail = `HTTP ${response.status}`;
      }
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}
