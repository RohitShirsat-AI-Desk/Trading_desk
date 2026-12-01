create table trades (
  id bigint generated always as identity primary key,
  user_id text not null default 'me',
  date date not null, instrument text not null, direction text not null,
  qty numeric not null, entry numeric not null, stop numeric, target numeric, exit numeric,
  setup text, mistake text, notes text, context jsonb,
  created_at timestamptz default now());
create table journal (
  user_id text not null default 'me', date date not null,
  plan text, review text, checklist jsonb, primary key (user_id, date));
create table settings (
  user_id text not null default 'me', key text not null, value jsonb,
  primary key (user_id, key));
alter table trades enable row level security;
alter table journal enable row level security;
alter table settings enable row level security;
