/** The longest secret name the API accepts (SecretCreateIn.name). */
export const SECRET_NAME_MAX = 200;

/** Why a secret name can't be saved, in words for the user, or null when it can. */
export function secretNameProblem(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return "Give the secret a name.";
  if (trimmed.length > SECRET_NAME_MAX) {
    return `Names can be up to ${SECRET_NAME_MAX} characters (this one has ${trimmed.length}).`;
  }
  return null;
}
