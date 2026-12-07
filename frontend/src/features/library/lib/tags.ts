/** 解析用户输入的标签：逗号、空格、顿号分隔，去掉 #、去重。 */
export function parseTags(input: string): string[] {
  const tags = input
    .split(/[\s,，、]+/)
    .map((tag) => tag.replace(/^#+/, '').trim())
    .filter((tag) => tag !== '');
  return Array.from(new Set(tags));
}
