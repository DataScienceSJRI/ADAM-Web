-- The phone uploads meal photos straight to Storage, signed in as the
-- participant. A `supabase db dump` leaves storage rules out, so without this
-- every upload is refused. Applied by `mini.sh up`; safe to run again.
-- This is the least the app needs, not a copy of production's rule.
drop policy if exists "signed-in users add meal photos" on storage.objects;
create policy "signed-in users add meal photos" on storage.objects
    for insert to authenticated
    with check (bucket_id = 'meal-images' and (storage.foldername(name))[1] = 'user');
