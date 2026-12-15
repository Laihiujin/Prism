"""Project the platform's visible account picker into the login dialog."""
import hashlib


async def account_choices(page):
    rows = await page.evaluate("""() => {
      const visible = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
      const title = [...document.querySelectorAll('body *')].find(el =>
        visible(el) && /^(请选择|选择)(要登录的)?视频号(登录)?[：:]?$/.test((el.textContent || '').trim()));
      if (!title) return [];
      let root = title.parentElement;
      while (root && ![...root.querySelectorAll('img')].some(visible)) root = root.parentElement;
      if (!root || root === document.body) return [];
      document.querySelectorAll('[data-prism-channel-choice]').forEach(el => el.removeAttribute('data-prism-channel-choice'));
      const area = img => { const r = img.getBoundingClientRect(); return r.width * r.height; };
      const candidates = [];
      const seen = new Set();
      for (const img of root.querySelectorAll('img')) {
        if (!visible(img)) continue;
        // 向上找到「一行账号」：有文字、高度合理。不再要求行内只有 1 张图——
        // 认证账号行里还有蓝色认证徽章图，旧逻辑会跳过真头像、把徽章当头像。
        let row = img.parentElement;
        while (row && row !== root) {
          const text = (row.innerText || '').trim();
          const rect = row.getBoundingClientRect();
          if (text && rect.height >= 24 && rect.height <= 160) break;
          row = row.parentElement;
        }
        if (!row || row === root || !visible(row) || seen.has(row)) continue;
        seen.add(row);
        const lines = (row.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
        if (!lines[0] || lines[0].length > 100) continue;
        // 行内最大的可见图片才是头像（徽章很小）
        const avatarImg = [...row.querySelectorAll('img')].filter(visible).sort((a, b) => area(b) - area(a))[0] || img;
        candidates.push({
          row,
          name: lines[0].replace(/\\s+/g, ' ').trim(),
          role: lines[1] || '',
          avatar: avatarImg.currentSrc || avatarImg.src || '',
          avatarArea: area(avatarImg),
        });
      }
      // 同一个账号在选号页会出现两次：真实头像一次、蓝色认证徽章一次，而徽章可能
      // 落在另一个行元素上，按行去重根本去不掉。按账号名归组后，用「组内最大面积」
      // 做相对判断丢掉徽章行——不用绝对像素阈值，免得误并同名但确实不同的两个账号。
      const groups = new Map();
      for (const c of candidates) {
        if (!groups.has(c.name)) groups.set(c.name, []);
        groups.get(c.name).push(c);
      }
      const kept = [];
      for (const list of groups.values()) {
        const maxArea = Math.max(...list.map(c => c.avatarArea));
        const pool = list.filter(c => c.avatarArea >= maxArea * 0.4);  // 徽章远小于头像
        const avatars = new Set();
        for (const c of pool) {
          if (c.avatar && avatars.has(c.avatar)) continue;
          if (c.avatar) avatars.add(c.avatar);
          kept.push(c);
          if (kept.length >= 30) break;
        }
        if (kept.length >= 30) break;
      }
      return kept.map((c, index) => {
        c.row.setAttribute('data-prism-channel-choice', String(index));
        return {name: c.name, role: c.role, avatar: c.avatar, index};
      });
    }""")
    result = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str):
            continue
        # Opaque session action token, never a platform identity or a DB user ID.
        identity = row['name'] + '\n' + row.get('avatar', '')
        token = str(int(hashlib.sha256(identity.encode()).hexdigest()[:15], 16))
        result.append({**row, 'account_id': token})
    return result


async def select_account(page, token):
    choices = await account_choices(page)
    matches = [row for row in choices if row['account_id'] == token]
    if len(matches) != 1:
        raise ValueError('账号选项已变化，请刷新后重新选择')
    await page.locator(f'[data-prism-channel-choice="{matches[0]["index"]}"]').click(timeout=3000)
