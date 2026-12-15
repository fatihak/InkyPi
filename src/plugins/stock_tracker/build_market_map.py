import json
import os
import urllib.request
import ssl

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MAP_PATH = os.path.join(PLUGIN_DIR, "market_map.json")

def generate_market_map(output_path=DEFAULT_MAP_PATH):
    print("[StockTracker] Generating market library...")
    market_data = []
    seen_symbols = set()

    def add_entry(symbol, name, exchange_label):
        if not symbol or not isinstance(symbol, str) or not name:
            return
        sym = symbol.strip().upper()
        if sym and sym not in seen_symbols and len(sym) <= 12:
            seen_symbols.add(sym)
            market_data.append({
                "s": sym,
                "n": str(name).strip(),
                "e": exchange_label
            })

    # 1. Core Indices & Commodities
    indices = [
        ("^GSPC", "S&P 500 Index", "INDEX"),
        ("^NDX", "Nasdaq 100 Index", "INDEX"),
        ("^FTSE", "FTSE 100 Index", "INDEX"),
        ("^STOXX", "STOXX Europe 600 Index", "INDEX"),
        ("^STOXX50E", "Euro Stoxx 50 Index", "INDEX"),
        ("^GDAXI", "DAX 40 Index", "INDEX"),
        ("GC=F", "Gold Futures", "COMMODITY"),
        ("SI=F", "Silver Futures", "COMMODITY"),
        ("CL=F", "Crude Oil Brent/WTI", "COMMODITY")
    ]
    for sym, name, cat in indices:
        add_entry(sym, name, cat)

    # 2. Key UK LSE ETFs
    uk_etfs = [
        ("VWRP.L", "Vanguard FTSE All-World (Acc)", "LSE ETF"),
        ("VWRL.L", "Vanguard FTSE All-World (Dist)", "LSE ETF"),
        ("VUAG.L", "Vanguard S&P 500 (Acc)", "LSE ETF"),
        ("VUSA.L", "Vanguard S&P 500 (Dist)", "LSE ETF"),
        ("VUKG.L", "Vanguard FTSE 100 (Acc)", "LSE ETF"),
        ("VMID.L", "Vanguard FTSE 250", "LSE ETF"),
        ("ISF.L",  "iShares Core FTSE 100", "LSE ETF"),
        ("EQQQ.L", "Invesco EQQQ Nasdaq-100", "LSE ETF")
    ]
    for sym, name, cat in uk_etfs:
        add_entry(sym, name, cat)

    # 2b. Major US-listed ETFs (NYSE Arca / Nasdaq).
    # The NASDAQ "stocks" screener used below returns equities only, not funds,
    # so these have to be added explicitly.
    us_etfs = [
        ("SPY", "SPDR S&P 500 ETF Trust"),
        ("VOO", "Vanguard S&P 500 ETF"),
        ("IVV", "iShares Core S&P 500 ETF"),
        ("QQQ", "Invesco QQQ Trust (Nasdaq 100)"),
        ("VTI", "Vanguard Total Stock Market ETF"),
        ("DIA", "SPDR Dow Jones Industrial Average ETF"),
        ("IWM", "iShares Russell 2000 ETF"),
        ("VUG", "Vanguard Growth ETF"),
        ("VTV", "Vanguard Value ETF"),
        ("SCHD", "Schwab US Dividend Equity ETF"),
        ("VYM", "Vanguard High Dividend Yield ETF"),
        ("VXUS", "Vanguard Total International Stock ETF"),
        ("VEA", "Vanguard FTSE Developed Markets ETF"),
        ("VWO", "Vanguard FTSE Emerging Markets ETF"),
        ("IEFA", "iShares Core MSCI EAFE ETF"),
        ("IEMG", "iShares Core MSCI Emerging Markets ETF"),
        ("EFA", "iShares MSCI EAFE ETF"),
        ("EEM", "iShares MSCI Emerging Markets ETF"),
        ("AGG", "iShares Core US Aggregate Bond ETF"),
        ("BND", "Vanguard Total Bond Market ETF"),
        ("TLT", "iShares 20+ Year Treasury Bond ETF"),
        ("LQD", "iShares iBoxx Investment Grade Corporate Bond ETF"),
        ("HYG", "iShares iBoxx High Yield Corporate Bond ETF"),
        ("VNQ", "Vanguard Real Estate ETF"),
        ("GLD", "SPDR Gold Shares"),
        ("IAU", "iShares Gold Trust"),
        ("SLV", "iShares Silver Trust"),
        ("ARKK", "ARK Innovation ETF"),
        ("SMH", "VanEck Semiconductor ETF"),
        ("SOXX", "iShares Semiconductor ETF"),
        ("XLK", "Technology Select Sector SPDR Fund"),
        ("XLF", "Financial Select Sector SPDR Fund"),
        ("XLE", "Energy Select Sector SPDR Fund"),
        ("XLV", "Health Care Select Sector SPDR Fund"),
        ("XLY", "Consumer Discretionary Select Sector SPDR Fund"),
        ("XLP", "Consumer Staples Select Sector SPDR Fund"),
        ("XLI", "Industrial Select Sector SPDR Fund"),
        ("XLU", "Utilities Select Sector SPDR Fund"),
        ("XLB", "Materials Select Sector SPDR Fund"),
        ("XLRE", "Real Estate Select Sector SPDR Fund"),
        ("XLC", "Communication Services Select Sector SPDR Fund"),
    ]
    for sym, name in us_etfs:
        add_entry(sym, name, "US ETF")

    # 3. FTSE 100 Constituents (.L Suffix)
    ftse_100_constituents = [
        ("III.L", "3i Group"), ("ADM.L", "Admiral Group"), ("AAF.L", "Airtel Africa"),
        ("ALW.L", "Alliance Witan"), ("AAL.L", "Anglo American"), ("ANTO.L", "Antofagasta"),
        ("AHT.L", "Ashtead Group"), ("ABF.L", "Associated British Foods"), ("AZN.L", "AstraZeneca"),
        ("AUTO.L", "Auto Trader Group"), ("AV.L", "Aviva"), ("BP.L", "BP"), ("BA.L", "BAE Systems"),
        ("BARC.L", "Barclays"), ("BDEV.L", "Barratt Redrow"), ("BATS.L", "British American Tobacco"),
        ("BLND.L", "British Land"), ("BT-A.L", "BT Group"), ("BNZL.L", "Bunzl"),
        ("BRBY.L", "Burberry Group"), ("CCL.L", "Carnival"), ("CNA.L", "Centrica"),
        ("CCEP.L", "Coca-Cola Europacific"), ("CPG.L", "Compass Group"), ("CTEC.L", "ConvaTec Group"),
        ("CRH.L", "CRH"), ("DGE.L", "Diageo"), ("DPLM.L", "Diplom"), ("ENT.L", "Entain"),
        ("EXPN.L", "Experian"), ("FCIT.L", "F&C Investment Trust"), ("FLTR.L", "Flutter Entertainment"),
        ("FRAS.L", "Frasers Group"), ("GLEN.L", "Glencore"), ("GSK.L", "GSK"),
        ("HIK.L", "Hikma Pharmaceuticals"), ("HLN.L", "Haleon"), ("HLMA.L", "Halma"),
        ("HSBA.L", "HSBC Holdings"), ("ICAG.L", "International Consolidated Airlines (IAG)"),
        ("IMB.L", "Imperial Brands"), ("INF.L", "Informa"), ("IHG.L", "InterContinental Hotels"),
        ("INVP.L", "Investec"), ("JD.L", "JD Sports Fashion"), ("KGF.L", "Kingfisher"),
        ("LAND.L", "Land Securities"), ("LGEN.L", "Legal & General"), ("LLOY.L", "Lloyds Banking Group"),
        ("LSEG.L", "London Stock Exchange Group"), ("MNG.L", "M&G"), ("MARKS.L", "Marks & Spencer"),
        ("MRO.L", "Melrose Industries"), ("MONY.L", "MONY Group"), ("NG.L", "National Grid"),
        ("NWG.L", "NatWest Group"), ("NXT.L", "Next"), ("OCDO.L", "Ocado Group"),
        ("PRU.L", "Prudential"), ("PSON.L", "Pearson"), ("PSH.L", "Pershing Square Holdings"),
        ("PERS.L", "Persimmon"), ("PHNX.L", "Phoenix Group"), ("REL.L", "RELX"),
        ("RTO.L", "Rentokil Initial"), ("RIO.L", "Rio Tinto"), ("RR.L", "Rolls-Royce Holdings"),
        ("SAGE.L", "Sage Group"), ("SBRY.L", "Sainsbury's"), ("SDR.L", "Schroders"),
        ("SMDS.L", "DS Smith"), ("SMIN.L", "Smiths Group"), ("SN.L", "Smith & Nephew"),
        ("SPX.L", "Spirax Group"), ("SSE.L", "SSE"), ("STAN.L", "Standard Chartered"),
        ("STJ.L", "St. James's Place"), ("SHEL.L", "Shell"), ("TSCO.L", "Tesco"),
        ("TW.L", "Taylor Wimpey"), ("ULVR.L", "Unilever"), ("UTG.L", "Unite Group"),
        ("UU.L", "United Utilities"), ("VOD.L", "Vodafone Group"), ("WEIR.L", "Weir Group"),
        ("WTB.L", "Whitbread"), ("WPP.L", "WPP")
    ]
    for sym, name in ftse_100_constituents:
        add_entry(sym, name, "FTSE 100")

    # 3b. STOXX Europe 600 - major constituents (curated, non-UK; UK names are
    # already covered by the FTSE 100 list above). Yahoo Finance local tickers.
    stoxx_600 = [
        # France - Euronext Paris (.PA)
        ("MC.PA", "LVMH"), ("OR.PA", "L'Oreal"), ("RMS.PA", "Hermes International"),
        ("TTE.PA", "TotalEnergies"), ("SU.PA", "Schneider Electric"), ("SAN.PA", "Sanofi"),
        ("AIR.PA", "Airbus"), ("AI.PA", "Air Liquide"), ("EL.PA", "EssilorLuxottica"),
        ("BNP.PA", "BNP Paribas"), ("CS.PA", "AXA"), ("DG.PA", "Vinci"),
        ("SAF.PA", "Safran"), ("KER.PA", "Kering"), ("BN.PA", "Danone"),
        ("RI.PA", "Pernod Ricard"), ("CAP.PA", "Capgemini"), ("ENGI.PA", "Engie"),
        ("ORA.PA", "Orange"), ("LR.PA", "Legrand"), ("PUB.PA", "Publicis Groupe"),
        ("HO.PA", "Thales"), ("ML.PA", "Michelin"), ("GLE.PA", "Societe Generale"),
        ("ACA.PA", "Credit Agricole"), ("VIE.PA", "Veolia Environnement"),
        ("DSY.PA", "Dassault Systemes"), ("EN.PA", "Bouygues"), ("SGO.PA", "Saint-Gobain"),
        ("RNO.PA", "Renault"), ("CA.PA", "Carrefour"), ("EDEN.PA", "Edenred"),
        # Germany - Xetra (.DE)
        ("SAP.DE", "SAP"), ("SIE.DE", "Siemens"), ("ALV.DE", "Allianz"),
        ("DTE.DE", "Deutsche Telekom"), ("MUV2.DE", "Munich Re"), ("MRK.DE", "Merck KGaA"),
        ("MBG.DE", "Mercedes-Benz Group"), ("BMW.DE", "BMW"), ("VOW3.DE", "Volkswagen"),
        ("BAS.DE", "BASF"), ("BAYN.DE", "Bayer"), ("IFX.DE", "Infineon Technologies"),
        ("DB1.DE", "Deutsche Boerse"), ("DBK.DE", "Deutsche Bank"), ("ADS.DE", "Adidas"),
        ("DHL.DE", "DHL Group"), ("RWE.DE", "RWE"), ("EOAN.DE", "E.ON"),
        ("HEN3.DE", "Henkel"), ("BEI.DE", "Beiersdorf"), ("FRE.DE", "Fresenius"),
        ("HNR1.DE", "Hannover Re"), ("CBK.DE", "Commerzbank"), ("CON.DE", "Continental"),
        ("HEI.DE", "Heidelberg Materials"), ("SY1.DE", "Symrise"), ("P911.DE", "Porsche AG"),
        ("PAH3.DE", "Porsche SE"), ("ZAL.DE", "Zalando"), ("SHL.DE", "Siemens Healthineers"),
        ("ENR.DE", "Siemens Energy"), ("BNR.DE", "Brenntag"), ("MTX.DE", "MTU Aero Engines"),
        ("RHM.DE", "Rheinmetall"), ("LHA.DE", "Lufthansa"),
        # Switzerland - SIX (.SW)
        ("NESN.SW", "Nestle"), ("RO.SW", "Roche Holding"), ("NOVN.SW", "Novartis"),
        ("ZURN.SW", "Zurich Insurance Group"), ("UBSG.SW", "UBS Group"), ("ABBN.SW", "ABB"),
        ("LONN.SW", "Lonza Group"), ("SIKA.SW", "Sika"), ("CFR.SW", "Richemont"),
        ("GIVN.SW", "Givaudan"), ("SREN.SW", "Swiss Re"), ("HOLN.SW", "Holcim"),
        ("PGHN.SW", "Partners Group"), ("SLHN.SW", "Swiss Life"), ("GEBN.SW", "Geberit"),
        ("SCMN.SW", "Swisscom"), ("SOON.SW", "Sonova"), ("ALC.SW", "Alcon"),
        ("STMN.SW", "Straumann"), ("BAER.SW", "Julius Baer"), ("KNIN.SW", "Kuehne + Nagel"),
        ("LOGN.SW", "Logitech"),
        # Netherlands - Euronext Amsterdam (.AS)
        ("ASML.AS", "ASML Holding"), ("PRX.AS", "Prosus"), ("INGA.AS", "ING Groep"),
        ("ADYEN.AS", "Adyen"), ("WKL.AS", "Wolters Kluwer"), ("AD.AS", "Ahold Delhaize"),
        ("PHIA.AS", "Philips"), ("HEIA.AS", "Heineken"), ("ASM.AS", "ASM International"),
        ("AKZA.AS", "Akzo Nobel"), ("KPN.AS", "KPN"), ("DSFIR.AS", "DSM-Firmenich"),
        ("RAND.AS", "Randstad"), ("MT.AS", "ArcelorMittal"), ("NN.AS", "NN Group"),
        ("AGN.AS", "Aegon"), ("UMG.AS", "Universal Music Group"), ("BESI.AS", "BE Semiconductor"),
        # Spain - Bolsa de Madrid (.MC)
        ("ITX.MC", "Inditex"), ("SAN.MC", "Banco Santander"), ("IBE.MC", "Iberdrola"),
        ("BBVA.MC", "BBVA"), ("CABK.MC", "CaixaBank"), ("AENA.MC", "Aena"),
        ("FER.MC", "Ferrovial"), ("TEF.MC", "Telefonica"), ("AMS.MC", "Amadeus IT Group"),
        ("REP.MC", "Repsol"), ("ELE.MC", "Endesa"), ("RED.MC", "Redeia"),
        ("NTGY.MC", "Naturgy Energy"), ("ACS.MC", "ACS"),
        # Italy - Borsa Italiana (.MI)
        ("ENEL.MI", "Enel"), ("ISP.MI", "Intesa Sanpaolo"), ("ENI.MI", "Eni"),
        ("UCG.MI", "UniCredit"), ("RACE.MI", "Ferrari"), ("G.MI", "Assicurazioni Generali"),
        ("STLAM.MI", "Stellantis"), ("STMMI.MI", "STMicroelectronics"), ("PST.MI", "Poste Italiane"),
        ("TIT.MI", "Telecom Italia"), ("MONC.MI", "Moncler"), ("PRY.MI", "Prysmian"),
        ("LDO.MI", "Leonardo"), ("SRG.MI", "Snam"), ("TRN.MI", "Terna"),
        ("BAMI.MI", "Banco BPM"), ("MB.MI", "Mediobanca"), ("CPR.MI", "Davide Campari-Milano"),
        # Sweden - Nasdaq Stockholm (.ST)
        ("ATCO-A.ST", "Atlas Copco A"), ("INVE-B.ST", "Investor B"), ("VOLV-B.ST", "Volvo B"),
        ("ERIC-B.ST", "Ericsson B"), ("HEXA-B.ST", "Hexagon B"), ("ASSA-B.ST", "Assa Abloy B"),
        ("SEB-A.ST", "SEB A"), ("SHB-A.ST", "Handelsbanken A"), ("SWED-A.ST", "Swedbank A"),
        ("SAND.ST", "Sandvik"), ("EVO.ST", "Evolution"), ("ESSITY-B.ST", "Essity B"),
        ("TELIA.ST", "Telia Company"), ("SKF-B.ST", "SKF B"), ("ALFA.ST", "Alfa Laval"),
        ("EPI-A.ST", "Epiroc A"), ("NDA-SE.ST", "Nordea Bank"), ("BOL.ST", "Boliden"),
        ("HM-B.ST", "H&M B"),
        # Denmark - Nasdaq Copenhagen (.CO)
        ("NOVO-B.CO", "Novo Nordisk B"), ("DSV.CO", "DSV"), ("ORSTED.CO", "Orsted"),
        ("MAERSK-B.CO", "A.P. Moller-Maersk B"), ("CARL-B.CO", "Carlsberg B"),
        ("COLO-B.CO", "Coloplast B"), ("GN.CO", "GN Store Nord"), ("VWS.CO", "Vestas Wind Systems"),
        ("DANSKE.CO", "Danske Bank"), ("TRYG.CO", "Tryg"), ("GMAB.CO", "Genmab"),
        # Finland - Nasdaq Helsinki (.HE)
        ("NOKIA.HE", "Nokia"), ("SAMPO.HE", "Sampo"), ("KNEBV.HE", "KONE"),
        ("NESTE.HE", "Neste"), ("FORTUM.HE", "Fortum"), ("UPM.HE", "UPM-Kymmene"),
        ("STERV.HE", "Stora Enso R"), ("WRT1V.HE", "Wartsila"), ("ELISA.HE", "Elisa"),
        ("ORNBV.HE", "Orion B"),
        # Norway - Oslo Bors (.OL)
        ("EQNR.OL", "Equinor"), ("DNB.OL", "DNB Bank"), ("TEL.OL", "Telenor"),
        ("NHY.OL", "Norsk Hydro"), ("MOWI.OL", "Mowi"), ("AKRBP.OL", "Aker BP"),
        ("ORK.OL", "Orkla"), ("YAR.OL", "Yara International"), ("KOG.OL", "Kongsberg Gruppen"),
        ("SALM.OL", "SalMar"),
        # Belgium - Euronext Brussels (.BR)
        ("ABI.BR", "Anheuser-Busch InBev"), ("KBC.BR", "KBC Group"), ("UCB.BR", "UCB"),
        ("GBLB.BR", "Groupe Bruxelles Lambert"), ("SOLB.BR", "Solvay"), ("UMI.BR", "Umicore"),
        ("ARGX.BR", "argenx"), ("AGS.BR", "Ageas"), ("PROX.BR", "Proximus"),
        # Ireland - Euronext Dublin (.IR)
        ("KRZ.IR", "Kerry Group"), ("KRX.IR", "Kingspan Group"), ("RYA.IR", "Ryanair Holdings"),
        # Austria - Wiener Boerse (.VI)
        ("OMV.VI", "OMV"), ("EBS.VI", "Erste Group Bank"), ("VER.VI", "Verbund"),
        ("ANDR.VI", "Andritz"), ("VOE.VI", "voestalpine"),
        # Portugal - Euronext Lisbon (.LS)
        ("EDP.LS", "EDP - Energias de Portugal"), ("GALP.LS", "Galp Energia"),
        ("JMT.LS", "Jeronimo Martins"),
    ]
    for sym, name in stoxx_600:
        add_entry(sym, name, "STOXX 600")

    # 4. Fetch ~4,000+ US Stocks Dynamically via NASDAQ API
    try:
        url = "https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=6000&download=true"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'application/json, text/plain, */*'
        }
        req = urllib.request.Request(url, headers=headers)
        context = ssl._create_unverified_context()
        
        with urllib.request.urlopen(req, context=context, timeout=12) as response:
            res_json = json.loads(response.read().decode('utf-8'))
            rows = res_json.get('data', {}).get('rows', [])
            for row in rows:
                sym = row.get('symbol', '').replace('/', '-')
                name = row.get('name', '')
                exchange = row.get('exchange', 'US')
                if sym and name:
                    add_entry(sym, name, exchange)
    except Exception as e:
        print(f"[StockTracker] NASDAQ API fetch error: {e}")

    # Write output to the plugin directory
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(market_data, f, indent=2, ensure_ascii=False)

    print(f"[StockTracker] Successfully saved {len(market_data)} assets to {output_path}")

if __name__ == "__main__":
    generate_market_map()