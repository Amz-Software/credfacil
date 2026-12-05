"""PDFs da API do vendedor (WeasyPrint), no mesmo estilo e com a mesma busca de recursos
locais dos PDFs do catálogo (`backoffice_api.catalogo.pdf`)."""
from django.template.loader import render_to_string
from django.utils import timezone

from backoffice_api.catalogo.pdf import BASE_URL_PDF, buscar_recurso_local
from vendas.services.proposta import PropostaComercial

TEMPLATE_PDF_PROPOSTA = 'proposta/proposta_comercial_pdf.html'


def html_da_proposta(proposta: PropostaComercial, *, loja) -> str:
    return render_to_string(TEMPLATE_PDF_PROPOSTA, {
        'proposta': proposta,
        'loja': loja,
        'data': timezone.localdate(),
    })


def gerar_pdf_proposta(proposta: PropostaComercial, *, loja) -> bytes:
    import weasyprint

    html = html_da_proposta(proposta, loja=loja)
    return weasyprint.HTML(string=html, base_url=BASE_URL_PDF, url_fetcher=buscar_recurso_local).write_pdf()
