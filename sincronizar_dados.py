"""Exporta dados consultáveis, reutilizando as funções de negócio de Ind.py."""
import ast
import re
import unicodedata
from pathlib import Path
import pandas as pd
import json
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dados_ia"
OUT.mkdir(exist_ok=True)
# Executa somente definições puras, nunca a interface Streamlit.
tree = ast.parse((ROOT / "Ind.py").read_text(encoding="utf-8-sig"))
names = {"MESES_PT","MESES_LONG","MESES_ARQUIVO","INICIO_ARQUIVOS_MENSAIS","FAT_2024_MES"}
funcs = {"normalize_col","normalize_product_key","parse_brl_number","safe_to_datetime","_to_ascii_lower","parse_mes_to_num","normalize_text_key","classificar_cliente","normalizar_classificacao_cliente","localizar_arquivo_cadastro_clientes","normalizar_documento","documentos_no_nome","chave_nome_cliente","colunas_documento","vincular_clientes","carregar_cadastro_clientes_externo","identificar_mes_ano_arquivo","carregar_vendas_mensais","identificar_mes_ano_arquivo_produtos","carregar_produtos_mensais"}
nodes = [n for n in tree.body if (isinstance(n,ast.FunctionDef) and n.name in funcs) or (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in names for t in n.targets))]
exec(compile(ast.Module(body=nodes,type_ignores=[]),"Ind.py","exec"),globals())
def read(sheet):
    d=pd.read_excel(ROOT/"base.xlsx",sheet_name=sheet)
    d.columns=[normalize_col(c) for c in d.columns]
    return d
def write(d,name):
    d.to_csv(OUT/name,index=False,float_format="%.2f")
cols=["DATA2","Valor total","Valor custo","Cliente","UF","LOCALIZAÇÃO","BAIRRO","CLASSIFICAÇÃO"]
v=read("RELATÓRIO DE VENDAS").copy()
v["DATA2"]=safe_to_datetime(v["DATA2"])
v=v[v.DATA2.notna()].copy()
for c in cols[1:3]: v[c]=v[c].apply(parse_brl_number)
for c in cols[3:]: v[c]=v[c].fillna("").astype(str).str.strip()
cad=carregar_cadastro_clientes_externo(ROOT)
v=v.drop_duplicates(subset=cols+colunas_documento(v)).copy()
v=vincular_clientes(v,cad,historico=True)
m, periods, files=carregar_vendas_mensais(ROOT,cad)
if periods:
    v=v.loc[[k not in periods for k in zip(v.DATA2.dt.year,v.DATA2.dt.month)]]
    v=pd.concat([v[cols],m[cols]],ignore_index=True)
v=v[cols].copy()
v["CLASSIFICAÇÃO"]=v["CLASSIFICAÇÃO"].apply(normalizar_classificacao_cliente)
# Mesma regra gerencial usada pelo dashboard.
v.loc[v["Cliente"].apply(normalize_text_key).str.contains(r"\bMERCADO\s+LIVRE\b",regex=True,na=False),"UF"]="MERCADO LIVRE"
v["mes"]=v.DATA2.dt.strftime("%Y-%m")
v["dia"]=v.DATA2.dt.strftime("%Y-%m-%d")
def agg(d,keys,value,cost):
    a=d.groupby(keys,dropna=False).agg(faturamento=(value,"sum"),custo=(cost,"sum")).reset_index()
    a["margem_bruta"]=a.faturamento-a.custo
    a["margem_pct"]=(100*a.margem_bruta/a.faturamento.where(a.faturamento!=0)).fillna(0)
    return a.round(2)
summary=agg(v,["mes"],"Valor total","Valor custo")
(OUT/"resumo_mensal.json").write_text(summary.to_json(orient="records",force_ascii=False,indent=2),encoding="utf-8")
write(agg(v,["dia"],"Valor total","Valor custo"),"vendas_diarias.csv")
# Arquivos analíticos por competência, para evitar respostas excessivamente grandes.
for mes,d in v.groupby("mes"):
    write(agg(d,["Cliente","UF","LOCALIZAÇÃO","BAIRRO","CLASSIFICAÇÃO"],"Valor total","Valor custo"),f"clientes_{mes}.csv")
p=read("BASE DE PRODUTOS")
pm, pp, pf=carregar_produtos_mensais(ROOT)
if pp:
    a=pd.to_numeric(p.ANO,errors="coerce")
    b=p["MÊS"].apply(parse_mes_to_num)
    p=p.loc[[k not in pp for k in zip(a,b)]]
    p=pd.concat([p,pm],ignore_index=True)
p["ano"]=pd.to_numeric(p.ANO,errors="coerce")
p["numero_mes"]=p["MÊS"].apply(parse_mes_to_num)
p=p.dropna(subset=["ano","numero_mes"]).copy()
p["mes"]=p.ano.astype(int).astype(str)+"-"+p.numero_mes.astype(int).astype(str).str.zfill(2)
l=read("LINHA")[["PRODUTO","CATEGORIA","GRUPO"]].copy()
l["key"]=l.PRODUTO.apply(normalize_product_key)
l=l[l.key!=""].drop_duplicates("key")
p["key"]=p.Produto.apply(normalize_product_key)
p=p.merge(l[["key","CATEGORIA","GRUPO"]],on="key",how="left")
for c in ["CATEGORIA","GRUPO"]: p[c]=p[c].fillna("NÃO CLASSIFICADO").replace("","NÃO CLASSIFICADO")
for c in ["Quantidade","Valor total","Custo total"]: p[c]=p[c].apply(parse_brl_number)
for mes,d in p.groupby("mes"):
    a=agg(d,["Produto","CATEGORIA","GRUPO"],"Valor total","Custo total")
    q=d.groupby(["Produto","CATEGORIA","GRUPO"],dropna=False).Quantidade.sum().reset_index()
    write(a.merge(q,on=["Produto","CATEGORIA","GRUPO"]),f"produtos_{mes}.csv")
write(agg(p,["mes","CATEGORIA","GRUPO"],"Valor total","Custo total"),"linhas.csv")
(OUT/"indice.json").write_text(json.dumps({"atualizado_utc":datetime.now(timezone.utc).isoformat(),"fontes_vendas":["base.xlsx"]+files,"fontes_produtos":["base.xlsx"]+pf,"arquivos":sorted(x.name for x in OUT.glob("*") if x.name!="indice.json"),"regra":"Vendas: competência mensal substitui histórico, duplicidades históricas removidas antes da vinculação; pedidos mensais distintos preservados; vínculo prioritário por CPF/CNPJ, nome exato único na ausência de documento; produtos são base separada."},ensure_ascii=False,indent=2),encoding="utf-8")
print(summary.to_string(index=False))
