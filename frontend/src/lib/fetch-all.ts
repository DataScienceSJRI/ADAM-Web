/** The database returns at most 1000 rows per request, whatever `.limit()` says. */
const PAGE = 1000;
const AT_ONCE = 6;

type Page<T> = { data: T[] | null; error: { message: string } | null };

/** Every row of a query. `page` builds the query afresh for one range and must
 * order it by a unique column, or rows can repeat or go missing between pages. */
export async function fetchAll<T>(page: (from: number, to: number) => PromiseLike<Page<T>>): Promise<Page<T>> {
  const rows: T[] = [];
  const first = await page(0, PAGE - 1);
  if (first.error) return first;
  rows.push(...(first.data ?? []));
  if (rows.length < PAGE) return { data: rows, error: null };

  // Several pages at a time: a long history then costs a few round trips, not dozens.
  for (let next = 1; ; next += AT_ONCE) {
    const pages = await Promise.all(
      Array.from({ length: AT_ONCE }, (_, i) => page((next + i) * PAGE, (next + i + 1) * PAGE - 1)),
    );
    for (const result of pages) {
      if (result.error) return result;
      rows.push(...(result.data ?? []));
      if ((result.data?.length ?? 0) < PAGE) return { data: rows, error: null };
    }
  }
}
