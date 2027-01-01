"""Species-backed offline assays for chromatography and bench analysers."""

from app.db.seeds.balance_metrics import SeedMetric


def _concentration(
    code: str, species: str, name: str, aliases: str, *, unit_label: str | None = None
) -> SeedMetric:
    basis = {
        "gamma_aminobutyric_acid": "gamma-aminobutyric acid",
        "citrate_3": "citrate (3−)",
        "succinate_2": "succinate (2−)",
        "fumarate_2": "fumarate (2−)",
        "l_malate_2": "L-malate (2−)",
        "two_oxoglutaric_acid": "2-oxoglutaric acid",
        "three_hydroxypropionic_acid": "3-hydroxypropionic acid",
        "cis_cis_muconic_acid": "cis,cis-muconic acid",
    }.get(species, species.replace("_", " ") if species.endswith("_acid") else name)
    return {
        "code": f"{code}_conc",
        "name": f"{name} concentration",
        "description": f"Concentration reported as {basis}",
        "measurement_category": "offline_assay",
        "is_timeseries": True,
        # The unit-bearing alias is indexed up to the first comma. A chemical
        # locant alone, such as 2 in 2,3-butanediol, must never become a label.
        "alternative_names": [name, f"{unit_label or name} (g/L)", *aliases.split("|")],
        "quantity_kind": "concentration",
        "species": species,
    }


ANALYTE_METRICS: list[SeedMetric] = [
    _concentration("alanine", "l_alanine", "Alanine", "L-Alanine|Ala|Alanin|Alanina"),
    _concentration("arginine", "l_arginine", "Arginine", "L-Arginine|Arg|Arginin|Arginina"),
    _concentration(
        "asparagine",
        "l_asparagine",
        "Asparagine",
        "L-Asparagine|Asn|Asp|Asp/Asn|Asparagin|Asparagina|ASNLB|ASNHB|ASNHD",
    ),
    _concentration(
        "aspartate",
        "l_aspartate",
        "Aspartate",
        "L-Aspartate|Asn|Asp/Asn|Aspartic acid|L-Aspartic acid|Asp|Aspartat|Asparaginsäure|"
        "Acide aspartique|Aspartato|Ácido aspártico|ASPB|ASPD",
    ),
    _concentration(
        "cysteine", "l_cysteine", "Cysteine", "L-Cysteine|Cys|Cystein|Cystéine|Cisteína"
    ),
    _concentration("cystine", "l_cystine", "Cystine", "L-Cystine|Cystin|Cistina"),
    _concentration("glycine", "glycine", "Glycine", "Glycin|Glicina|Gly"),
    _concentration("histidine", "l_histidine", "Histidine", "L-Histidine|His|Histidin|Histidina"),
    _concentration(
        "isoleucine", "l_isoleucine", "Isoleucine", "L-Isoleucine|Ile|Isoleucin|Isoleucina"
    ),
    _concentration("leucine", "l_leucine", "Leucine", "L-Leucine|Leu|Leucin|Leucina"),
    _concentration("lysine", "l_lysine", "Lysine", "L-Lysine|Lys|Lysin|L-Lysin|Lisina|L-Lisina"),
    _concentration(
        "methionine",
        "l_methionine",
        "Methionine",
        "L-Methionine|Met|Methionin|Méthionine|Metionina",
    ),
    _concentration(
        "phenylalanine",
        "l_phenylalanine",
        "Phenylalanine",
        "L-Phenylalanine|Phe|Phenylalanin|Phénylalanine|Fenilalanina",
    ),
    _concentration("proline", "l_proline", "Proline", "L-Proline|Pro|Prolin|Prolina"),
    _concentration("serine", "l_serine", "Serine", "L-Serine|Ser|Serin|Sérine|Serina"),
    _concentration(
        "threonine", "l_threonine", "Threonine", "L-Threonine|Thr|Threonin|Thréonine|Treonina"
    ),
    _concentration(
        "tryptophan", "l_tryptophan", "Tryptophan", "L-Tryptophan|Trp|Tryptophane|Triptófano"
    ),
    _concentration("tyrosine", "l_tyrosine", "Tyrosine", "L-Tyrosine|Tyr|Tyrosin|Tirosina"),
    _concentration("valine", "l_valine", "Valine", "L-Valine|Val|Valin|Valina"),
    _concentration("ornithine", "l_ornithine", "Ornithine", "L-Ornithine|Orn|Ornithin|Ornitina"),
    _concentration("citrulline", "l_citrulline", "Citrulline", "L-Citrulline|Citrullin|Citrulina"),
    _concentration(
        "gaba",
        "gamma_aminobutyric_acid",
        "GABA",
        "Gamma-aminobutyric acid|γ-Aminobutyric acid|4-Aminobutyric acid|"
        "Gamma-Aminobuttersäure|Acide gamma-aminobutyrique|Ácido gamma-aminobutírico",
    ),
    _concentration("taurine", "taurine", "Taurine", "Taurin|Taurina"),
    _concentration(
        "citrate",
        "citrate_3",
        "Citrate",
        "Citric acid|Citrat|Zitrat|Zitronensäure|Citronensäure|Acide citrique|Citrato|"
        "Ácido cítrico",
    ),
    _concentration(
        "succinate",
        "succinate_2",
        "Succinate",
        "Succinic acid|Succinat|Bernsteinsäure|Acide succinique|Succinato|Ácido succínico",
    ),
    _concentration(
        "fumarate",
        "fumarate_2",
        "Fumarate",
        "Fumaric acid|Fumarat|Fumarsäure|Acide fumarique|Fumarato|Ácido fumárico",
    ),
    _concentration(
        "malate",
        "l_malate_2",
        "Malate",
        "Malic acid|L-Malate|L-Malic acid|Malat|Äpfelsäure|Apfelsäure|Acide malique|Malato|"
        "Ácido málico|Mal",
    ),
    _concentration(
        "pyruvate",
        "pyruvate",
        "Pyruvate",
        "Pyruvic acid|Pyruvat|Brenztraubensäure|Acide pyruvique|Piruvato|Ácido pirúvico|PYRB",
    ),
    _concentration(
        "oxoglutarate",
        "two_oxoglutaric_acid",
        "2-Oxoglutarate",
        "2-Oxoglutaric acid|Alpha-ketoglutarate|α-Ketoglutarate|Alpha-ketoglutaric acid|"
        "2-Ketoglutarate|2-Oxoglutarat|2-Oxoglutarato",
    ),
    _concentration(
        "formate",
        "formate",
        "Formate",
        "Formic acid|Formiat|Ameisensäure|Acide formique|Formiato|Ácido fórmico",
    ),
    _concentration(
        "propionate",
        "propionate",
        "Propionate",
        "Propionic acid|Propionat|Propionsäure|Acide propionique|Propionato|Ácido propiónico",
    ),
    _concentration(
        "butyrate",
        "butyrate",
        "Butyrate",
        "Butyric acid|Butanoic acid|n-Butyrate|Butyrat|Buttersäure|Acide butyrique|Butirato|"
        "Ácido butírico|But",
    ),
    _concentration(
        "isobutyrate",
        "isobutyric_acid",
        "Isobutyrate",
        "Isobutyric acid|Isobutyrat|Isobuttersäure|Acide isobutyrique|Isobutirato|"
        "Ácido isobutírico",
    ),
    _concentration(
        "valerate",
        "valeric_acid",
        "Valerate",
        "Valeric acid|Pentanoic acid|Valerat|Valeriansäure|Acide valérique|Valerato|Ácido valérico",
    ),
    _concentration(
        "isovalerate",
        "isovaleric_acid",
        "Isovalerate",
        "Isovaleric acid|Isovalerat|Isovaleriansäure|Acide isovalérique|Isovalerato|"
        "Ácido isovalérico",
    ),
    _concentration(
        "itaconate",
        "itaconic_acid",
        "Itaconate",
        "Itaconic acid|Itaconat|Itaconsäure|Acide itaconique|Itaconato|Ácido itacónico",
    ),
    _concentration(
        "gluconate",
        "d_gluconate",
        "Gluconate",
        "Gluconic acid|D-Gluconate|D-Gluconic acid|Gluconat|Gluconsäure|Acide gluconique|"
        "Gluconato|Ácido glucónico",
    ),
    _concentration(
        "oxalate",
        "oxalate",
        "Oxalate",
        "Oxalic acid|Oxalat|Oxalsäure|Acide oxalique|Oxalato|Ácido oxálico",
    ),
    _concentration(
        "hydroxypropionate",
        "three_hydroxypropionic_acid",
        "3-Hydroxypropionate",
        "3-Hydroxypropionic acid|3-HP|3-Hydroxypropionat|Acide 3-hydroxypropionique|"
        "3-Hidroxipropionato",
    ),
    _concentration(
        "muconate",
        "cis_cis_muconic_acid",
        "cis,cis-Muconate",
        "cis,cis-Muconic acid|cis-cis-Muconate|cis-cis-Muconic acid|cis-cis-Muconat|"
        "Acide cis-cis-muconique|cis-cis-Muconato",
        unit_label="cis-cis-Muconate",
    ),
    _concentration("fructose", "d_fructose", "Fructose", "D-Fructose|Fruktose|Fructosa"),
    _concentration("galactose", "d_galactose", "Galactose", "D-Galactose|Galaktose|Galactosa"),
    _concentration("mannose", "d_mannose", "Mannose", "D-Mannose|Manosa"),
    _concentration("xylose", "d_xylose", "Xylose", "D-Xylose|Xilosa|Xyl"),
    _concentration("arabinose", "l_arabinose", "Arabinose", "L-Arabinose|Arabinosa"),
    _concentration("sucrose", "sucrose", "Sucrose", "Saccharose|Sacarosa"),
    _concentration("maltose", "maltose", "Maltose", "Maltosa|Mal"),
    _concentration("maltotriose", "maltotriose", "Maltotriose", "Maltotriosa"),
    _concentration("trehalose", "trehalose", "Trehalose", "Tréhalose|Trehalosa"),
    _concentration("cellobiose", "cellobiose", "Cellobiose", "Celobiosa"),
    _concentration("xylitol", "xylitol", "Xylitol", "Xylit"),
    _concentration("sorbitol", "d_sorbitol", "Sorbitol", "D-Sorbitol|Glucitol|Sorbit"),
    _concentration("mannitol", "d_mannitol", "Mannitol", "D-Mannitol|Mannit|Manitol"),
    _concentration("erythritol", "erythritol", "Erythritol", "Erythrit|Érythritol|Eritritol"),
    _concentration("arabitol", "d_arabitol", "Arabitol", "D-Arabitol|Arabinitol|Arabit"),
    _concentration(
        "glucosamine", "d_glucosamine", "Glucosamine", "D-Glucosamine|Glucosamin|Glucosamina"
    ),
    _concentration(
        "butanol",
        "one_butanol",
        "1-Butanol",
        "n-Butanol|Butan-1-ol|Butylalkohol|Alcohol n-butílico|But",
    ),
    _concentration(
        "isobutanol",
        "isobutanol",
        "Isobutanol",
        "Isobutyl alcohol|2-Methyl-1-propanol|Isobutylalkohol|Alcool isobutylique|"
        "Alcohol isobutílico",
    ),
    _concentration(
        "propanol",
        "one_propanol",
        "1-Propanol",
        "n-Propanol|Propan-1-ol|n-Propyl alcohol|Propylalkohol|Alcohol n-propílico",
    ),
    _concentration(
        "isopropanol",
        "two_propanol",
        "Isopropanol",
        "2-Propanol|Propan-2-ol|Isopropyl alcohol|Isopropylalkohol|Alcool isopropylique|"
        "Alcohol isopropílico",
    ),
    _concentration("acetone", "acetone", "Acetone", "Propanone|Aceton|Acétone|Acetona"),
    _concentration(
        "acetoin",
        "acetoin",
        "Acetoin",
        "3-Hydroxy-2-butanone|Acétoïne|Acetoína|Acetylmethylcarbinol",
    ),
    _concentration(
        "acetaldehyde",
        "acetaldehyde",
        "Acetaldehyde",
        "Ethanal|Acetaldehyd|Acétaldéhyde|Acetaldehído",
    ),
    _concentration(
        "butanediol_23",
        "two_three_butanediol",
        "2,3-Butanediol",
        "Butane-2,3-diol|2,3-BDO|2,3-Butylenglykol|2,3-Butandiol|2,3-Butanodiol|23-BDO|23BDO",
        unit_label="23-BDO",
    ),
    _concentration(
        "propanediol_13",
        "one_three_propanediol",
        "1,3-Propanediol",
        "Propane-1,3-diol|1,3-PDO|1,3-Propandiol|1,3-Propanodiol|13-PDO|13PDO",
        unit_label="13-PDO",
    ),
    _concentration(
        "butanediol_14",
        "one_four_butanediol",
        "1,4-Butanediol",
        "Butane-1,4-diol|1,4-BDO|1,4-Butandiol|1,4-Butanodiol|14-BDO|14BDO",
        unit_label="14-BDO",
    ),
    _concentration(
        "isoamyl_alcohol",
        "isoamyl_alcohol",
        "3-Methyl-1-butanol",
        "Isoamyl alcohol|Isopentyl alcohol|Isoamylalkohol|Alcool isoamylique|Alcohol isoamílico",
    ),
    _concentration(
        "ethyl_acetate",
        "ethyl_acetate",
        "Ethyl acetate",
        "Ethylacetat|Essigsäureethylester|Acétate d’éthyle|Acetato de etilo",
    ),
    _concentration("furfural", "furfural", "Furfural", "2-Furaldehyde|Furfurol|Furaldehído"),
    _concentration(
        "hmf",
        "five_hydroxymethyl_furfural",
        "5-Hydroxymethylfurfural",
        "HMF|5-HMF|5-Hydroxymethylfurfurol|Hydroxymethylfurfural|5-Hidroximetilfurfural",
    ),
    _concentration("urea", "urea", "Urea", "Carbamide|Harnstoff|Urée|Carbamida|URB"),
    _concentration(
        "cholesterol", "cholesterol", "Cholesterol", "Cholesterin|Cholestérol|Colesterol"
    ),
    _concentration(
        "ammonium",
        "ammonium",
        "Ammonium ion",
        "Ammoniumion|Ammonium-Ion|Ion ammonium|Ion amonio|Ión amonio",
    ),
    _concentration(
        "phosphate",
        "phosphate",
        "Phosphate",
        "PO4|PO4³⁻|Phosphat|Orthophosphate|Fosfato|PHO2B|PHO2D",
    ),
    _concentration("sulfate", "sulfate", "Sulfate", "Sulphate|SO4|SO4²⁻|Sulfat|Sulfato"),
    _concentration("nitrate", "nitrate", "Nitrate", "NO3|NO3-|Nitrat|Nitrato"),
    _concentration("sodium", "sodium", "Sodium", "Na+|Na⁺|Natrium|Sodio|NAB"),
    _concentration("potassium", "potassium", "Potassium", "K+|K⁺|Kalium|Potasio|KB"),
    _concentration("calcium", "calcium", "Calcium", "Ca++|Ca2+|Ca²⁺|Kalzium|Calcio|CA2B|CA2D"),
    _concentration("magnesium", "magnesium", "Magnesium", "Mg++|Mg2+|Mg²⁺|Magnésium|Magnesio|MG2B"),
    _concentration("chloride", "chloride", "Chloride", "Cl-|Cl⁻|Chlorid|Chlorure|Cloruro"),
    _concentration(
        "ferrous",
        "ferrous",
        "Ferrous iron",
        "Fe2+|Fe²⁺|Ferrous ion|Eisen II|Fer ferreux|Hierro ferroso|Iron|Fe|FE2D|FE2B",
    ),
    _concentration(
        "ferric",
        "ferric",
        "Ferric iron",
        "Fe3+|Fe³⁺|Ferric ion|Eisen III|Fer ferrique|Hierro férrico|Iron|Fe|FE2D|FE2B",
    ),
    _concentration(
        "bicarbonate",
        "bicarbonate",
        "Bicarbonate",
        "HCO3|HCO3-|Hydrogencarbonate|Hydrogencarbonat|Bicarbonato",
    ),
    {
        "code": "ldh_activity",
        "name": "Lactate dehydrogenase activity",
        "description": "LDH catalytic activity per litre",
        "measurement_category": "offline_assay",
        "is_timeseries": True,
        "alternative_names": [
            "LDH",
            "LDH activity",
            "LDH (U/L)",
            "Lactate dehydrogenase",
            "Laktatdehydrogenase",
            "Lactato deshidrogenasa",
            "LDH2B",
            "LDH2D",
        ],
    },
]
