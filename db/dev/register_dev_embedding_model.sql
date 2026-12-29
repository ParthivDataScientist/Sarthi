-- Development only. Registers the local Ollama model; production registers its own the same way.
-- Afterwards, once vectors are loaded: select global.create_embedding_index('<id returned here>');
insert into core.embedding_models (provider, model_name, version, dimensions, status)
values ('ollama', 'qwen3-embedding:0.6b', '1', 1024, 'active')
on conflict (provider, model_name, version, dimensions) do update set status = excluded.status
returning id;
