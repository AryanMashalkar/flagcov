// The demo shop, in JavaScript. Behaviour depends on Flagsmith flags read through OpenFeature.
import { OpenFeature } from '@openfeature/server-sdk';

const EXPRESS_COURIER_SLOTS = { mumbai: 4, pune: 2 }; // no slots configured for other cities yet

export async function checkout(cartTotal, userId, { city = 'mumbai', plan = 'free' } = {}) {
  const client = OpenFeature.getClient();
  const ctx = { targetingKey: userId, plan };
  const flow = await client.getStringValue('checkout_flow', 'classic', ctx);
  const threshold = await client.getNumberValue('free_shipping_threshold', 999, ctx);
  const shipping = cartTotal >= threshold ? 0 : 49;
  let steps;
  let etaDays;
  if (flow === 'one_page') [steps, etaDays] = [1, 3];
  else if (flow === 'express') [steps, etaDays] = [1, Math.floor(4 / (EXPRESS_COURIER_SLOTS[city] ?? 0))]; // Infinity for unknown cities
  else if (flow === 'invoice') [steps, etaDays] = [2, 5];
  else [steps, etaDays] = [3, 4];
  return { flow, steps, shipping, etaDays, total: cartTotal + shipping };
}

export async function homepage(userId, plan = 'free') {
  const client = OpenFeature.getClient();
  const ctx = { targetingKey: userId, plan };
  return {
    theme: (await client.getBooleanValue('dark_mode', false, ctx)) ? 'dark' : 'light',
    search: (await client.getBooleanValue('new_search', false, ctx)) ? 'v2' : 'v1',
    recommendations: await client.getBooleanValue('recommendation_v2', false, ctx),
  };
}
