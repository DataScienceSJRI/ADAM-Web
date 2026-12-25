import type { SupabaseClient } from "@supabase/supabase-js";

/** Admins see every participant, whoever recruited them. The role is the one in
 * UserRoles, the same one the backend goes by. */
export async function isAdminUser(supabase: SupabaseClient, userId: string | null | undefined): Promise<boolean> {
  if (!userId) return false;
  const { data } = await supabase.from("UserRoles").select("role").eq("user_id", userId).limit(1);
  return data?.[0]?.role === "admin";
}
