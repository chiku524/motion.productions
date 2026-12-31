/** Read the four fields encoded by Python without guessing presence on legacy rows. */
export function audioProfile(key: string, storedRole: string | null) {
  const parts = key.split(":");
  if (parts.length !== 5 || parts[0] !== "audio2") return {};
  try {
    const [role, mood, tempo, presence] = parts.slice(1).map(decodeURIComponent);
    if (!presence || role !== (storedRole || "ambient").trim().toLowerCase()) return {};
    return { mood, tempo, presence };
  } catch {
    return {};
  }
}
