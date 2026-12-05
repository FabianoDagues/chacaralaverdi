"""Leitura determinística: nenhuma API externa e nenhum produto adivinhado."""
import re
import unicodedata


def normalized(value):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD',value.casefold()) if not unicodedata.combining(c)).split())


def document(value):
    return re.sub(r'\D','',value)


def parse_orders(source):
    blocks=[];errors=[];current=None
    if not source.strip():return [],['Cole pelo menos um pedido.']
    if len(source)>50000:return [],['Limite de 50.000 caracteres por importação.']
    for lineno,raw in enumerate(source.splitlines(),1):
        line=raw.strip()
        if not line:continue
        is_cnpj=bool(re.fullmatch(r'(?:cnpj\s*:?\s*)?[\d./-]+',line,re.I) and len(document(line))==14)
        item=re.fullmatch(r'([+-]?\d+(?:[.,]\d+)?)\s+(?:de\s+)?(.+)',line,re.I) if not is_cnpj else None
        if item:
            if current is None:
                errors.append(f'Linha {lineno}: informe o cliente antes dos produtos.');continue
            q=item.group(1)
            if not q.isdigit() or not 0<int(q)<=999999999:
                errors.append(f'Linha {lineno}: quantidade deve ser inteira e maior que zero.');continue
            current['items'].append((int(q),item.group(2).strip(),lineno))
        else:
            # CNPJ can complement the store name before the first item.
            if is_cnpj and current and not current['items'] and not current.get('cnpj'):
                current['cnpj']=document(line)
            else:
                current={'heading':line,'cnpj':document(line) if is_cnpj else None,'items':[],'line':lineno}
                blocks.append(current)
    for b in blocks:
        if not b['items']:errors.append(f"Linha {b['line']}: nenhum item após '{b['heading']}'.")
    if len(blocks)>50:errors.append('Importe no máximo 50 clientes por vez.')
    return blocks,errors


def match_name(value,objects,fields):
    key=normalized(value)
    return [obj for obj in objects if any(normalized(getattr(obj,f,None) or '')==key for f in fields)]
