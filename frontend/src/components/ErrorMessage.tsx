import { ApiError } from "../api/client";

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "backend_unreachable" || error.code === "network_error") {
      return "The backend is not reachable. Is it running?";
    }
    return error.message;
  }
  return "Something went wrong.";
}

export function ErrorMessage({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="error" role="alert">
      {describeError(error)}
    </p>
  );
}
