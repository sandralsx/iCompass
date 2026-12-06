export const PASSWORD_MIN_LENGTH = 6;
export function passwordLongEnough(password: string): boolean {
  return Array.from(password).length >= PASSWORD_MIN_LENGTH;
}
