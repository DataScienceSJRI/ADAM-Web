import type { SupabaseClient } from "@supabase/supabase-js";

/** Admins see every participant, whoever recruited them. The role is the one in
 * UserRoles, the same one the backend goes by. UserRoles."user_id" holds a staff
 * member's email address, not their auth id. */
export async function isAdminUser(supabase: SupabaseClient, email: string | null | undefined): Promise<boolean> {
  if (!email) return false;
  const { data } = await supabase.from("UserRoles").select("role").eq("user_id", email).limit(1);
  return data?.[0]?.role === "admin";
}
