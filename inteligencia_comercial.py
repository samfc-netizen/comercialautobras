"""Detalhamento de vendas por cliente, produto e geografia (margem a custo atual)."""
from pathlib import Path
import re
import unicodedata
import pandas as pd

REGIOES = {
    **dict.fromkeys("AC AP AM PA RO RR TO".split(), "Norte"),
    **dict.fromkeys("AL BA CE MA PB PE PI RN SE".split(), "Nordeste"),
    **dict.fromkeys("DF GO MT MS".split(), "Centro-Oeste"),
    **dict.fromkeys("ES MG RJ SP".split(), "Sudeste"),
    **dict.fromkeys("PR RS SC".split(), "Sul"),
}
COORDS = {
    "AC":(-8.77,-70.55),"AL":(-9.62,-36.82),"AP":(1.41,-51.77),"AM":(-3.47,-65.10),
    "BA":(-12.96,-41.70),"CE":(-5.20,-39.53),"DF":(-15.78,-47.93),"ES":(-19.19,-40.34),
    "GO":(-15.98,-49.86),"MA":(-5.42,-45.44),"MT":(-12.64,-55.42),"MS":(-20.51,-54.54),
    "MG":(-18.10,-44.38),"PA":(-3.79,-52.48),"PB":(-7.28,-36.72),"PR":(-24.89,-51.55),
    "PE":(-8.38,-37.86),"PI":(-6.60,-42.28),"RJ":(-22.25,-42.66),"RN":(-5.81,-36.59),
    "RS":(-30.17,-53.50),"RO":(-10.83,-63.34),"RR":(1.99,-61.33),"SC":(-27.45,-50.95),
    "SP":(-22.19,-48.79),"SE":(-10.57,-37.45),"TO":(-9.46,-48.26),
}
OBRIGATORIAS = ["Data","Nº da venda","Cliente","Produto","Cód. interno","Quantidade",
                "Valor unitário","Valor total","Cliente › CPF / CNPJ","Cliente › Razão social",
                "Produto › Custo atual"]


def _texto(v):
    return "" if pd.isna(v) else str(v).strip()


def _nome(v):
    s = unicodedata.normalize("NFKD", _texto(v).upper())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", s)).strip()


def _numero(v):
    """Mantém ausente como NaN, sem confundir falta de custo com custo zero."""
    if pd.isna(v) or not _texto(v):
        return float("nan")
    if isinstance(v, (int, float)):
        return float(v)
    s = _texto(v).replace("R$","").replace(" ","").replace("\xa0","")
    if "," in s:
        s = s.replace(".","").replace(",",".")
    try:
        return float(s)
    except ValueError:
        return float("nan")


def ler_detalhamento(pasta, normalizar_documento, documentos_no_nome, vincular_clientes,
                     cadastro, vendas_historicas=None):
    """Lê arquivos anuais sem remover linhas comerciais idênticas de um mesmo pedido."""
    frames, fontes, erros = [], [], []
    arquivos = sorted(Path(pasta).glob("*.xlsx"))
    for arq in arquivos:
        m = re.fullmatch(r"VENDA(?:S)? DETALHADA(?:S)? (20\d{2})", _nome(arq.stem))
        if not m:
            continue
        try:
            raw = pd.read_excel(arq, header=1, dtype=object)
            raw.columns = [str(c).strip() for c in raw.columns]
            missing = [c for c in OBRIGATORIAS if c not in raw.columns]
            if missing:
                raise ValueError("colunas obrigatórias ausentes: " + ", ".join(missing))
            raw["DATA2"] = pd.to_datetime(raw["Data"], dayfirst=True, errors="coerce")
            d = raw.loc[raw["DATA2"].notna() & raw["Cliente"].notna() & raw["Produto"].notna()].copy()
            if not d["DATA2"].dt.year.eq(int(m[1])).all():
                raise ValueError("a competência dos itens não corresponde ao ano do arquivo")
            for c in ["Quantidade","Valor unitário","Valor total","Produto › Custo atual"]:
                d[c] = d[c].map(_numero)
            if d[["Quantidade","Valor total"]].isna().any().any():
                raise ValueError("existem itens sem quantidade ou valor total válido")
            # O valor total do item é a fonte oficial para preço efetivamente pago.
            d["Custo informado"] = d["Produto › Custo atual"].gt(0)
            d["Custo estimado"] = (d["Quantidade"]*d["Produto › Custo atual"]).where(d["Custo informado"])
            d["Venda com custo"] = d["Valor total"].where(d["Custo informado"],0.0)
            d["Margem estimada"] = (d["Valor total"]-d["Custo estimado"]).where(d["Custo informado"])
            d["Cliente"] = d["Cliente"].map(_texto)
            d["Razao"] = d["Cliente › Razão social"].map(_texto)
            d["CPF/CNPJ"] = d["Cliente › CPF / CNPJ"]
            d["DOC"] = d["CPF/CNPJ"].map(normalizar_documento)
            d["NOME_KEY"] = d["Cliente"].map(_nome)
            # Uma linha por documento e nome para o cadastro, sem multiplicar itens.
            geo = d[["Cliente","CPF/CNPJ"]].drop_duplicates().copy()
            geo = vincular_clientes(geo, cadastro)
            geo = geo[["Cliente","CPF/CNPJ","UF","CADASTRO_ENCONTRADO","MOTIVO_PENDENCIA"]]
            d = d.merge(geo, on=["Cliente","CPF/CNPJ"], how="left", validate="many_to_one")
            d["UF"] = d["UF"].map(lambda v:_texto(v).upper())
            d.loc[~d["UF"].isin(REGIOES),"UF"] = ""
            # Histórico: somente complemento inequívoco para vendas SEM documento, sem conflito cadastral.
            if vendas_historicas is not None and not vendas_historicas.empty:
                hist = vendas_historicas[["Cliente","UF"]].copy()
                hist["NOME_KEY"] = hist["Cliente"].map(_nome)
                hist["UF"] = hist["UF"].map(lambda v:_texto(v).upper())
                hist = hist[hist["UF"].isin(REGIOES) & hist["NOME_KEY"].ne("")]
                u = hist.groupby("NOME_KEY")["UF"].agg(lambda s: s.iloc[0] if s.nunique()==1 else "")
                mask = d["UF"].eq("") & d["DOC"].eq("") & d["MOTIVO_PENDENCIA"].eq("NOME NÃO LOCALIZADO")
                mask &= ~d["Cliente"].map(lambda x: bool(documentos_no_nome(x)))
                d.loc[mask,"UF"] = d.loc[mask,"NOME_KEY"].map(u).fillna("")
            ml = d["NOME_KEY"].str.contains(r"\bMERCADO LIVRE\b",regex=True,na=False)
            d.loc[ml,"UF"] = "MERCADO LIVRE"
            d["UF"] = d["UF"].replace("", "NÃO INFORMADO")
            d["Região"] = d["UF"].map(REGIOES).fillna("Sem UF identificada")
            d.loc[ml,"Região"] = "Mercado Livre"
            # Agrupa produtos pelo código, preservando variantes de descrição.
            d["Codigo"] = d["Cód. interno"].map(_texto).str.replace(r"\.0$","",regex=True)
            d["Produto"] = d["Produto"].map(_texto)
            d["PROD_ID"] = d["Codigo"].where(d["Codigo"].ne(""), "NOME:"+d["Produto"].map(_nome))
            frames.append(d)
            fontes.append(f"{arq.name} · {len(d):,} itens".replace(",","."))
        except Exception as exc:
            erros.append(f"{arq.name}: {exc}")
    if not frames:
        return pd.DataFrame(), fontes, erros
    d = pd.concat(frames,ignore_index=True)
    # Documento prioritário; nome só une registros sem documento se associado a um único documento.
    assoc = d.loc[d["DOC"].ne("") & d["NOME_KEY"].ne("")].groupby("NOME_KEY")["DOC"].agg(
        lambda s: s.iloc[0] if s.nunique()==1 else "")
    inferido = d["NOME_KEY"].map(assoc).fillna("")
    doc_final = d["DOC"].where(d["DOC"].ne(""),inferido)
    d["CLIENTE_ID"] = ("DOC:"+doc_final).where(doc_final.ne(""),"NOME:"+d["NOME_KEY"])
    # Seletores mostram o nome, nunca o documento em uma coluna independente.
    d["Nome exibição"] = d["Razao"].where(d["Razao"].ne(""),d["Cliente"])
    def mais_comum(s):
        s = s[s.ne("")]
        return s.value_counts().index[0] if not s.empty else "Não informado"
    nomes = d.groupby("CLIENTE_ID")["Nome exibição"].agg(mais_comum)
    repetidos = nomes.duplicated(keep=False)
    if repetidos.any():
        ids = nomes[repetidos].groupby(nomes[repetidos]).cumcount()+1
        nomes.loc[repetidos] = nomes[repetidos]+" · cadastro "+ids.astype(str)
    d["Cliente análise"] = d["CLIENTE_ID"].map(nomes)
    produto = d.groupby("PROD_ID")["Produto"].agg(mais_comum)
    d["Produto análise"] = d["PROD_ID"].map(produto)
    # Propaga a UF apenas quando a mesma identidade tem uma UF válida inequívoca.
    uf_unica = d[d.UF.isin(REGIOES)].groupby("CLIENTE_ID")["UF"].agg(
        lambda s:s.iloc[0] if s.nunique()==1 else "")
    # Não preenche divergências nem documentos não encontrados por associação incerta.
    mask = d.UF.eq("NÃO INFORMADO") & d["MOTIVO_PENDENCIA"].eq("NOME NÃO LOCALIZADO") & d.DOC.eq("")
    d.loc[mask,"UF"] = d.loc[mask,"CLIENTE_ID"].map(uf_unica).fillna("").replace("","NÃO INFORMADO")
    d["Região"] = d.UF.map(REGIOES).fillna("Sem UF identificada")
    d.loc[d.UF.eq("MERCADO LIVRE"),"Região"]="Mercado Livre"
    return d, fontes, erros


def agregar(d, chaves):
    a = d.groupby(chaves, dropna=False, as_index=False).agg(
        Faturamento=("Valor total","sum"), Quantidade=("Quantidade","sum"),
        Custo_estimado=("Custo estimado",lambda x:x.sum(min_count=1)),
        Margem_estimada=("Margem estimada",lambda x:x.sum(min_count=1)),
        Vendas_com_custo=("Venda com custo","sum"),
        Itens=("Valor total","size"), Itens_com_custo=("Custo informado","sum"),
        Clientes=("CLIENTE_ID","nunique"), Produtos=("PROD_ID","nunique"),
    )
    a["Preço médio pago"] = a["Faturamento"].div(a["Quantidade"].where(a["Quantidade"]!=0))
    a["Margem estimada %"] = 100*a["Margem_estimada"].div(a["Vendas_com_custo"].where(a["Vendas_com_custo"]!=0))
    a["Cobertura custo %"] = 100*a["Itens_com_custo"].div(a["Itens"])
    return a


def totais_detalhamento(d):
    """Totais do recorte e margem ponderada apenas sobre itens com custo válido."""
    faturamento = d["Valor total"].sum()
    quantidade = d["Quantidade"].sum()
    com_custo = d.loc[d["Custo informado"].fillna(False)]
    receita_com_custo = com_custo["Valor total"].sum()
    margem = com_custo["Margem estimada"].sum(min_count=1)
    margem_pct = 100 * margem / receita_com_custo if receita_com_custo != 0 and pd.notna(margem) else None
    return faturamento, quantidade, margem_pct


def render_inteligencia(st, go, px, pasta, normalizar_documento, documentos_no_nome,
                         vincular_clientes, cadastro, vendas_historicas, ano_padrao):
    st.header("Detalhamento e Inteligência Comercial")
    d, fontes, erros = ler_detalhamento(pasta,normalizar_documento,documentos_no_nome,
                                        vincular_clientes,cadastro,vendas_historicas)
    for erro in erros:
        st.warning(erro)
    if d.empty:
        st.info("Adicione os arquivos venda detalhada 2025.xlsx e venda detalhada 2026.xlsx ao repositório.")
        return
    st.caption("Fontes: "+" | ".join(fontes))
    st.caption("Período independente dos demais painéis: usa as datas efetivas dos arquivos detalhados.")
    anos = sorted(d.DATA2.dt.year.unique().tolist())
    opções = ["Todos os anos"]+anos
    ano = st.selectbox("Ano da análise detalhada",opções,index=opções.index(ano_padrao) if ano_padrao in anos else len(opções)-1,key="ic_ano")
    f = d if ano=="Todos os anos" else d[d.DATA2.dt.year.eq(ano)]
    min_d,max_d = f.DATA2.min().date(),f.DATA2.max().date()
    periodo = st.date_input("Período do detalhamento",(min_d,max_d),min_value=min_d,max_value=max_d,key=f"ic_periodo_{ano}")
    if not isinstance(periodo,(list,tuple)) or len(periodo)!=2:
        st.info("Selecione a data inicial e final.")
        return
    f = f[f.DATA2.dt.date.between(periodo[0],periodo[1])].copy()
    if f.empty:
        st.info("Não há itens no período selecionado.")
        return
    def br(v):
        return "—" if pd.isna(v) else f"R$ {v:,.2f}".replace(",","@").replace(".",",").replace("@",".")
    def mostrar_totais(sub):
        fat, qtd, margem_pct = totais_detalhamento(sub)
        qtd_br = f"{qtd:,.2f}".replace(",","@").replace(".",",").replace("@",".")
        if qtd_br.endswith(",00"):
            qtd_br = qtd_br[:-3]
        margem_br = "—" if margem_pct is None or pd.isna(margem_pct) else f"{margem_pct:.2f}%".replace(".",",")
        col_fat, col_qtd, col_margem = st.columns(3)
        col_fat.metric("Faturamento total", br(fat))
        col_qtd.metric("Quantidade total", qtd_br)
        col_margem.metric("Margem média estimada", margem_br)
        st.caption("Margem ponderada pelo faturamento dos itens com custo informado.")

    st.warning("Margem estimada com o custo atual do cadastro, não com o custo histórico da venda. Itens sem custo positivo ficam fora do cálculo de margem; a cobertura é exibida na tabela.")
    k = st.columns(4)
    k[0].metric("Faturamento detalhado",br(f["Valor total"].sum()))
    k[1].metric("Clientes",f["CLIENTE_ID"].nunique())
    k[2].metric("Produtos",f["PROD_ID"].nunique())
    k[3].metric("Itens com custo",f"{f['Custo informado'].mean():.1%}")
    tab_c, tab_p, tab_m = st.tabs(["Cliente → Produtos","Produto → Clientes","Mapa de distribuição"])
    op_ord = ["Faturamento","Quantidade","Preço médio pago","Margem_estimada","Margem estimada %","Cobertura custo %"]
    labels = {"Margem_estimada":"Margem estimada (R$)","Custo_estimado":"Custo estimado (R$)"}
    def tabela(a,chaves,key,extra=()):
        sort = st.selectbox("Ordenar por",op_ord,format_func=lambda x:labels.get(x,x),key=key+"_ord")
        ordem = st.radio("Ordem",["Maior para menor","Menor para maior"],horizontal=True,key=key+"_direcao")
        a = a.sort_values(sort,ascending=ordem=="Menor para maior",na_position="last")
        cols = list(chaves)+list(extra)+["Quantidade","Faturamento","Preço médio pago","Custo_estimado","Margem_estimada","Margem estimada %","Cobertura custo %"]
        show = a[cols].rename(columns=labels)
        cc = {c:st.column_config.NumberColumn(c,format="R$ %.2f") for c in ["Faturamento","Preço médio pago","Custo estimado (R$)","Margem estimada (R$)"]}
        cc.update({c:st.column_config.NumberColumn(c,format="%.2f%%") for c in ["Margem estimada %","Cobertura custo %"]})
        st.dataframe(show,use_container_width=True,hide_index=True,column_config=cc)
        st.download_button("Baixar tabela CSV",show.to_csv(index=False,sep=";",decimal=",").encode("utf-8-sig"),file_name=key+".csv",mime="text/csv",key=key+"_csv")
        return a
    clientes = f.groupby("CLIENTE_ID")["Cliente análise"].first().to_dict()
    produtos = f.groupby("PROD_ID")["Produto análise"].first().to_dict()
    prod_op = sorted(produtos,key=lambda x:produtos[x].casefold())
    with tab_c:
        cli = st.selectbox("Selecione o cliente",sorted(clientes,key=lambda x:clientes[x].casefold()),format_func=clientes.get,key="ic_cli")
        sub = f[f.CLIENTE_ID.eq(cli)]
        st.subheader("Produtos comprados")
        mostrar_totais(sub)
        tabela(agregar(sub,["PROD_ID","Produto análise"]).rename(columns={"PROD_ID":"Código","Produto análise":"Produto"}),["Código","Produto"],"ic_cliente_produtos")
    with tab_p:
        prod = st.selectbox("Selecione o produto",prod_op,format_func=lambda x:f"{produtos[x]} · {x}",key="ic_prod")
        sub = f[f.PROD_ID.eq(prod)]
        st.subheader("Clientes que compraram")
        mostrar_totais(sub)
        tabela(agregar(sub,["Cliente análise"]).rename(columns={"Cliente análise":"Cliente"}),["Cliente"],"ic_produto_clientes")
    with tab_m:
        prodm = st.selectbox("Selecione o produto para mapear",prod_op,format_func=lambda x:f"{produtos[x]} · {x}",key="ic_prod_mapa")
        sub = f[f.PROD_ID.eq(prodm)]
        mostrar_totais(sub)
        metrica = st.radio("Indicador do mapa",["Faturamento","Quantidade"],horizontal=True,key="ic_ind_mapa")
        uf = agregar(sub,["UF","Região"])
        total = uf[metrica].sum()
        uf["Participação %"] = 100*uf[metrica]/total if total else 0.0
        reg = uf.groupby("Região",as_index=False)[["Faturamento","Quantidade"]].sum().sort_values(metrica,ascending=False)
        reg["Participação %"] = 100*reg[metrica]/total if total else 0.0
        valid = uf[uf.UF.isin(COORDS)].copy()
        valid["lat"] = valid.UF.map(lambda x:COORDS[x][0])
        valid["lon"] = valid.UF.map(lambda x:COORDS[x][1])
        maximo = valid[metrica].abs().max() if not valid.empty else 0
        sizes = 12+30*(valid[metrica].abs()/maximo if maximo else 0)
        fig = go.Figure(go.Scattergeo(lat=valid.lat,lon=valid.lon,mode="markers+text",text=valid.UF,
            textposition="top center",customdata=valid[["UF","Região","Faturamento","Quantidade","Participação %"]],
            marker=dict(size=sizes,color=valid[metrica],colorscale="Blues",showscale=True,colorbar=dict(title=metrica),line=dict(width=1,color="#294C68")),
            hovertemplate="<b>%{customdata[0]} · %{customdata[1]}</b><br>Faturamento: R$ %{customdata[2]:,.2f}<br>Quantidade: %{customdata[3]:,.2f}<br>Participação: %{customdata[4]:.2f}%<extra></extra>"))
        fig.update_geos(scope="south america",projection_type="mercator",lataxis_range=[-35,6],lonaxis_range=[-75,-32],showland=True,landcolor="#EEF3F8",showcountries=True,countrycolor="#AAB7C4",showcoastlines=True)
        fig.update_layout(height=610,margin=dict(l=0,r=0,t=10,b=0))
        esquerda,direita=st.columns([1.4,1])
        with esquerda:
            st.subheader("Distribuição por UF")
            st.plotly_chart(fig,use_container_width=True,key="ic_fig_mapa")
        with direita:
            st.subheader("Participação regional")
            b = px.bar(reg,x=metrica,y="Região",orientation="h",text="Participação %",color="Região")
            b.update_traces(texttemplate="%{text:.1f}%")
            b.update_layout(showlegend=False,yaxis={"categoryorder":"total ascending"},height=420,margin=dict(l=10,r=10,t=5,b=10))
            st.plotly_chart(b,use_container_width=True,key="ic_fig_reg")
        st.caption("Mercado Livre e vendas sem UF identificada permanecem nos totais e tabelas, mas não são posicionados no mapa. A UF representa o cadastro do cliente, não necessariamente o destino de entrega.")
        st.subheader("Detalhamento por UF")
        show = uf[["UF","Região","Faturamento","Quantidade","Clientes","Participação %"]].sort_values(metrica,ascending=False)
        st.dataframe(show,use_container_width=True,hide_index=True,column_config={"Faturamento":st.column_config.NumberColumn(format="R$ %.2f"),"Participação %":st.column_config.NumberColumn(format="%.2f%%")})
        st.download_button("Baixar distribuição por UF",show.to_csv(index=False,sep=";",decimal=",").encode("utf-8-sig"),"distribuicao_produto_uf.csv","text/csv",key="ic_uf_csv")
        st.subheader("Resumo por região")
        st.dataframe(reg,use_container_width=True,hide_index=True,column_config={"Faturamento":st.column_config.NumberColumn(format="R$ %.2f"),"Participação %":st.column_config.NumberColumn(format="%.2f%%")})
