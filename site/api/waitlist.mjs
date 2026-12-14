import { createHash } from 'node:crypto';
import { put } from '@vercel/blob';

export default async function waitlist(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  if (req.method !== 'POST') return res.status(405).end();
  if (req.headers['content-type']?.split(';')[0] !== 'application/json') return res.status(415).end();
  if (req.body?.website) return res.status(200).json({ok:true});
  const email = typeof req.body?.email === 'string' ? req.body.email.trim().toLowerCase() : '';
  if (email.length > 254 || !/^[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+$/.test(email)) {
    return res.status(400).json({ok:false});
  }
  const key = createHash('sha256').update(email).digest('hex');
  try {
    await put(`waitlist/${key}.json`, JSON.stringify({email, joined:new Date().toISOString()}), {
      access:'private', addRandomSuffix:false, allowOverwrite:true, contentType:'application/json'
    });
    return res.status(200).json({ok:true});
  } catch {
    return res.status(503).json({ok:false});
  }
}
