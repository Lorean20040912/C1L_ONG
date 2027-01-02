export interface StoredFile {
  id: string;
  document_id: string | null;
  bank_import_id: string | null;
  file_name: string | null;
  status: "pending" | "uploaded" | "error";
  attempts: number;
  last_error: string | null;
  remote_url: string | null;
  remote_path: string | null;
  desired_path: string | null;
  uploaded_at: string | null;
  updated_at: string | null;
}

export interface StorageConnection {
  configured: boolean;
  id: string | null;
  provider: "local" | "google_drive" | null;
  name: string | null;
  root_path: string | null;
  auth_mode: "service_account" | "oauth" | null;
  is_active: boolean;
  has_refresh_token: boolean;
  last_check_at: string | null;
  last_check_ok: boolean | null;
  last_check_message: string | null;
  last_sync_at: string | null;
  env: { local_available: boolean; service_account_configured: boolean; oauth_client_configured: boolean };
  counts: { pending: number; uploaded: number; error: number };
}

export const STATUS_LABELS: Record<StoredFile["status"], string> = {
  pending: "în așteptare",
  uploaded: "încărcat",
  error: "eroare",
};

export function toBase64(buf: ArrayBuffer): string {
  let s = "";
  const bytes = new Uint8Array(buf);
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
