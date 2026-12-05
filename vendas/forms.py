import copy

from django import forms
from django.db.models import OuterRef, Exists
from accounts.models import User
from accounts.permissions import user_is_analista_or_admin
from estoque.models import Estoque, EstoqueImei
from produtos.models import Marca, Produto, Parcelamento
from .models import *
from .services.opcao_preco import ErroDeCampo, congelar_opcao, resolver_opcao_da_analise, validar_entrada_da_opcao
from .services.preco import preco_da_analise
from django_select2.forms import Select2Widget, ModelSelect2Widget, Select2MultipleWidget
from django_select2.forms import ModelSelect2MultipleWidget, HeavySelect2Widget
from collections import OrderedDict
from datetime import date


def user_can_manage_obteve_contato(user):
    return user_is_analista_or_admin(user)


def erro_pelo_menos_um_contato(form_adicional, form_informacao):
    """Regra: pelo menos UM dos dois contatos (Adicional ou Informação Pessoal)
    deve estar completo (nome + contato + endereço). Retorna a mensagem de erro
    se nenhum estiver completo, ou None caso a regra seja satisfeita."""
    def _completo(nome, contato, endereco):
        return bool(
            (nome or '').strip() and (contato or '').strip() and (endereco or '').strip()
        )

    adicional_ok = _completo(
        form_adicional.cleaned_data.get('nome_adicional'),
        form_adicional.cleaned_data.get('contato'),
        form_adicional.cleaned_data.get('endereco_adicional'),
    )
    pessoal_ok = _completo(
        form_informacao.cleaned_data.get('nome_pessoal'),
        form_informacao.cleaned_data.get('contato_pessoal'),
        form_informacao.cleaned_data.get('endereco_pessoal'),
    )
    if not adicional_ok and not pessoal_ok:
        return (
            'Preencha ao menos um contato completo (Contato Adicional ou '
            'Informação Pessoal) com nome, contato e endereço.'
        )
    return None


def normalize_loja(loja):
    if loja and not hasattr(loja, 'produtos_permitidos_qs'):
        return Loja.objects.filter(pk=loja).first()
    return loja


def clean_phone_number(value, label='Telefone'):
    if not value:
        return ''
    telefone = value.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
    if not telefone.isdigit():
        raise forms.ValidationError(f'{label} deve conter apenas números.')
    if len(telefone) < 10 or len(telefone) > 11:
        raise forms.ValidationError(f'{label} deve ter entre 10 e 11 dígitos.')
    return telefone


class ProdutoChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        marca_str = f" ({obj.marca.nome})" if obj.marca_id else ""
        if obj.is_iphone:
            if obj.tipo:
                return f"{obj.nome}{marca_str} - {obj.tipo}"
            return f"{obj.nome}{marca_str}"
        else:
            entrada = obj.entrada_cliente or 0
            entrada_fmt = f"R$ {entrada:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            return f"{obj.nome}{marca_str} - Entrada: {entrada_fmt}"

class EstoqueImeiSelectWidgetEdit(HeavySelect2Widget):
    data_view = 'estoque:estoque-imei-search-edit'
    
    def render(self, name, value, attrs=None, renderer=None):
        # Se houver um valor, insere a opção inicial no HTML
        initial_options = []
        if value:
            try:
                imei_obj = self.get_queryset().get(pk=value)
                # Monta o texto da opção igual ao utilizado na view de busca
                text = f'{imei_obj.imei} - {imei_obj.produto.nome} - {imei_obj.vendido}'
                initial_options = [(imei_obj.pk, text)]
                # Se desejar, pode inserir também um atributo no select para uso no JS:
                if attrs is None:
                    attrs = {}
                attrs['data-initial-text'] = text
            except Exception:
                initial_options = [(value, value)]
        
        # Armazena as opções originais (se houver)
        original_choices = list(self.choices)
        # Mescla a opção inicial com as demais
        choices = initial_options + original_choices
        self.choices = choices
        rendered = super().render(name, value, attrs, renderer)
        # Restaura as opções originais para evitar efeitos colaterais
        self.choices = original_choices
        return rendered

class EstoqueImeiSelectWidget(HeavySelect2Widget):
    data_view = 'estoque:estoque-imei-search'


class ClienteForm(forms.ModelForm):
    recebe_auxilio = forms.TypedChoiceField(
        label='Recebe Auxílio*',
        choices=[('', '---------'), ('True', 'Sim'), ('False', 'Não')],
        coerce=lambda v: True if v == 'True' else (False if v == 'False' else None),
        required=True,
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    class Meta:
        model = Cliente
        fields = '__all__'
        exclude = ['comprovantes', 'contato_adicional', 'informacao_pessoal','loja', 'email', 'observacao_cliente']
        widgets = {
            'nome': forms.TextInput(attrs={'class': 'form-control'}),
            'telefone': forms.TextInput(attrs={'class': 'form-control tel'}),
            'telefone_secundario': forms.TextInput(attrs={'class': 'form-control tel'}),
            'cpf': forms.TextInput(attrs={'class': 'form-control cpf'}),
            'nascimento': forms.DateInput(
                attrs={'class': 'form-control', 'type': 'date'},
                format='%Y-%m-%d'
            ),
            'rg': forms.TextInput(attrs={'class': 'form-control rg'}),
            'cep': forms.TextInput(attrs={'class': 'form-control cep'}),
            'bairro': forms.TextInput(attrs={'class': 'form-control'}),
            'endereco': forms.TextInput(attrs={'class': 'form-control'}),
            'cidade': forms.TextInput(attrs={'class': 'form-control'}),
            'profissao': forms.TextInput(attrs={'class': 'form-control'}),
            'quantidade_dependentes': forms.NumberInput(attrs={'class': 'form-control'}),
            'total_renda': forms.TextInput(attrs={'class': 'form-control money'}),
        }
        labels = {
            'nome': 'Nome*',
            'telefone': 'Telefone principal*',
            'telefone_secundario': 'Telefone secundário (opcional)',
            'cpf': 'CPF*',
            'nascimento': 'Data de Nascimento*',
            'rg': 'RG*',
            'cep': 'CEP*',
            'bairro': 'Bairro*',
            'endereco': 'Endereço*',
            'cidade': 'Cidade*',
            'profissao': 'Profissão*',
            'quantidade_dependentes': 'Quantidade de Dependentes*',
            'total_renda': 'Total de Renda*',
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name not in ['email']:
                field.required = True
        # RG e CEP nao sao obrigatorios no fluxo de solicitacao via API.
        if 'rg' in self.fields:
            self.fields['rg'].required = False
        if 'cep' in self.fields:
            self.fields['cep'].required = False
        self.fields['telefone_secundario'].required = False
        # Garante que a escolha vazia force seleção
        self.fields['recebe_auxilio'].choices = [('', '---------'), ('True', 'Sim'), ('False', 'Não')]
                
        if self.instance and self.instance.pk:
            is_analista = bool(user and user.groups.filter(name='ANALISTA').exists())
            ac = getattr(self.instance, 'analise_credito', None)
            venda_gerada = bool(ac and ac.venda)
            status_em_analise = bool(ac and ac.status == 'EA')
            can_edit_finished = bool(
                user and (is_analista or user.has_perm('vendas.can_edit_finished_sale'))
            )
            can_change_status = bool(user and user.has_perm('vendas.change_status_analise'))

            def _disable_all():
                for fname in ['nome','telefone','telefone_secundario','cpf','nascimento','rg','cep','bairro','endereco','cidade','recebe_auxilio','total_renda','observacao_cliente','quantidade_dependentes','profissao']:
                    if fname in self.fields:
                        self.fields[fname].disabled = True

            if venda_gerada and not can_edit_finished:
                _disable_all()
            elif not status_em_analise and not (is_analista or can_change_status):
                _disable_all()

    def clean_telefone(self):
        return clean_phone_number(self.cleaned_data.get('telefone'), 'Telefone principal')

    def clean_telefone_secundario(self):
        return clean_phone_number(self.cleaned_data.get('telefone_secundario'), 'Telefone secundário')
    
    def clean_cpf(self):
        cpf = self.cleaned_data.get('cpf')
        if cpf:
            cpf = cpf.replace('.', '').replace('-', '')
            if not cpf.isdigit():
                raise forms.ValidationError("CPF deve conter apenas números.")
            if len(cpf) != 11:
                raise forms.ValidationError("CPF deve ter exatamente 11 dígitos.")
        return cpf

    def clean_rg(self):
        rg = self.cleaned_data.get('rg')
        if rg:
            rg = rg.replace('.', '').replace('-', '')
            if not rg.isdigit():
                raise forms.ValidationError("RG deve conter apenas números.")
            if len(rg) < 7 or len(rg) > 12:
                raise forms.ValidationError("RG deve ter entre 7 e 12 dígitos.")
        return rg
    
    def clean_cep(self):
        cep = self.cleaned_data.get('cep')
        if cep:
            cep = cep.replace('-', '').replace('.', '')
            if not cep.isdigit():
                raise forms.ValidationError("CEP deve conter apenas números.")
            if len(cep) != 8:
                raise forms.ValidationError("CEP deve ter exatamente 8 dígitos.")
        return cep

    def clean(self):
        cleaned_data = super().clean()
        telefone = cleaned_data.get('telefone')
        telefone_secundario = cleaned_data.get('telefone_secundario')
        if telefone and telefone_secundario and telefone == telefone_secundario:
            self.add_error('telefone_secundario', 'O telefone secundário deve ser diferente do principal.')
        nascimento = cleaned_data.get('nascimento')
        # Validação de idade mínima: 22 anos (erro no campo CPF)
        if nascimento:
            today = date.today()
            age = today.year - nascimento.year - ((today.month, today.day) < (nascimento.month, nascimento.day))
            if age < 22:
                self.add_error('cpf', 'Cliente deve ter pelo menos 22 anos.')
        return cleaned_data
    
class ClienteTelefoneForm(forms.ModelForm):
    class Meta:
        model = Cliente
        fields = '__all__'
        exclude = ['comprovantes', 'contato_adicional', 'informacao_pessoal','loja']
        widgets = {
            'nome': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'telefone': forms.TextInput(attrs={'class': 'form-control tel'}),
            'telefone_secundario': forms.TextInput(attrs={'class': 'form-control tel'}),
            'cpf': forms.TextInput(attrs={'class': 'form-control'}),
            'nascimento': forms.DateInput(
                attrs={'class': 'form-control', 'type': 'date'},
                format='%Y-%m-%d'
            ),
            'rg': forms.TextInput(attrs={'class': 'form-control'}),
            'cep': forms.TextInput(attrs={'class': 'form-control'}),
            'bairro': forms.TextInput(attrs={'class': 'form-control'}),
            'endereco': forms.TextInput(attrs={'class': 'form-control'}),
            'cidade': forms.TextInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'nome': 'Nome*',
            'telefone': 'Telefone principal*',
            'telefone_secundario': 'Telefone secundário (opcional)',
            'cpf': 'CPF*',
            'nascimento': 'Data de Nascimento*',
            'rg': 'RG*',
            'cep': 'CEP*',
            'bairro': 'Bairro*',
            'endereco': 'Endereço*',
            'cidade': 'Cidade*',
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name in ['telefone', 'telefone_secundario']:
                field.required = name == 'telefone'
                field.disabled = False
            else:
                field.required = False
                field.disabled = True

    def clean_telefone(self):
        return clean_phone_number(self.cleaned_data.get('telefone'), 'Telefone principal')

    def clean_telefone_secundario(self):
        return clean_phone_number(self.cleaned_data.get('telefone_secundario'), 'Telefone secundário')

    def clean(self):
        cleaned_data = super().clean()
        telefone = cleaned_data.get('telefone')
        telefone_secundario = cleaned_data.get('telefone_secundario')
        if telefone and telefone_secundario and telefone == telefone_secundario:
            self.add_error('telefone_secundario', 'O telefone secundário deve ser diferente do principal.')
        return cleaned_data


class ContatoAdicionalForm(forms.ModelForm):
    class Meta:
        model = ContatoAdicional
        fields = '__all__'
        exclude = ['cliente', 'loja']
        widgets = {
            'nome_adicional': forms.TextInput(attrs={'class': 'form-control'}),
            'contato': forms.TextInput(attrs={'class': 'form-control tel'}),
            'endereco_adicional': forms.TextInput(attrs={'class': 'form-control'}),
            'obteve_contato': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
        
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        # Ambos os blocos de contato são opcionais no nível do campo; a regra
        # "pelo menos um contato completo" é validada na view/serializer.
        for name, field in self.fields.items():
            field.required = False

        can_view_obteve = user_can_manage_obteve_contato(user)
        if not can_view_obteve:
            self.fields.pop('obteve_contato', None)
        else:
            self.fields['obteve_contato'].required = False
            self.fields['obteve_contato'].initial = False
            self.fields['obteve_contato'].initial = False

        if self.instance and self.instance.pk:
            ac = getattr(self.instance.cliente, 'analise_credito', None)
            venda_gerada = bool(ac and ac.venda)
            # ANALISTA/ADMIN (ou permissão de editar venda finalizada) podem editar
            # os números mesmo após a venda gerada; os demais só antes disso.
            pode_editar_numeros = user_is_analista_or_admin(user) or bool(
                user and user.has_perm('vendas.can_edit_finished_sale')
            )

            def _disable(*names):
                for n in names:
                    if n in self.fields:
                        self.fields[n].disabled = True

            base_fields = ['nome_adicional','contato','endereco_adicional']
            if can_view_obteve and 'obteve_contato' in self.fields:
                base_fields.append('obteve_contato')

            if venda_gerada and not pode_editar_numeros:
                _disable(*base_fields)

    def clean_contato(self):
        contato = self.cleaned_data.get('contato')
        if contato:
            contato = contato.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
            if not contato.isdigit():
                raise forms.ValidationError("Contato deve conter apenas números.")
            if len(contato) < 10 or len(contato) > 11:
                raise forms.ValidationError("Contato deve ter entre 10 e 11 dígitos.")
        return contato
    
    
class ContatoAdicionalEditForm(forms.ModelForm):
    class Meta:
        model = ContatoAdicional
        fields = '__all__'
        exclude = ['cliente', 'loja']
        widgets = {
            'nome_adicional': forms.TextInput(attrs={'class': 'form-control'}),
            'contato': forms.TextInput(attrs={'class': 'form-control tel'}),
            'endereco_adicional': forms.TextInput(attrs={'class': 'form-control'}),
            'obteve_contato': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
        
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        can_view_obteve = user_can_manage_obteve_contato(user)
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.disabled = True
        if not can_view_obteve:
            self.fields.pop('obteve_contato', None)
        else:
            self.fields['obteve_contato'].required = False
            self.fields['obteve_contato'].initial = False

    def clean_contato(self):
        contato = self.cleaned_data.get('contato')
        if contato:
            contato = contato.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
            if not contato.isdigit():
                raise forms.ValidationError("Contato deve conter apenas números.")
            if len(contato) < 10 or len(contato) > 11:
                raise forms.ValidationError("Contato deve ter entre 10 e 11 dígitos.")
        return contato

class InformacaoPessoalForm(forms.ModelForm):
    nome_pessoal = forms.CharField(label='Nome', required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    contato_pessoal = forms.CharField(label='Contato', required=False, widget=forms.TextInput(attrs={'class': 'form-control tel'}))
    endereco_pessoal = forms.CharField(label='Endereço', required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    obteve_contato_pessoal = forms.TypedChoiceField(
        label='Obteve Contato',
        required=False,
        choices=[('', '---------'), ('True', 'Sim'), ('False', 'Não')],
        coerce=lambda value: True if value in (True, 'True', 1, '1') else (False if value in (False, 'False', 0, '0') else None),
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    class Meta:
        model = InformacaoPessoal
        fields = '__all__'
        exclude = ['cliente', 'loja', 'nome', 'contato', 'endereco', 'obteve_contato']
        
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        self.fields['nome_pessoal'].initial = self.instance.nome
        self.fields['contato_pessoal'].initial = self.instance.contato
        self.fields['endereco_pessoal'].initial = self.instance.endereco
        
        can_view_obteve = user_can_manage_obteve_contato(user)
        if can_view_obteve and 'obteve_contato_pessoal' in self.fields:
            if self.instance and self.instance.pk:
                current = self.instance.obteve_contato
                if current is True:
                    self.fields['obteve_contato_pessoal'].initial = 'True'
                elif current is False:
                    self.fields['obteve_contato_pessoal'].initial = 'False'
                else:
                    self.fields['obteve_contato_pessoal'].initial = 'False'
            else:
                self.fields['obteve_contato_pessoal'].initial = 'False'
        else:
            self.fields.pop('obteve_contato_pessoal', None)
                
        if self.instance and self.instance.pk:
            ac = getattr(self.instance.cliente, 'analise_credito', None)
            venda_gerada = bool(ac and ac.venda)
            # ANALISTA/ADMIN (ou permissão de editar venda finalizada) podem editar
            # os números mesmo após a venda gerada; os demais só antes disso.
            pode_editar_numeros = user_is_analista_or_admin(user) or bool(
                user and user.has_perm('vendas.can_edit_finished_sale')
            )

            def _disable(*names):
                for n in names:
                    if n in self.fields:
                        self.fields[n].disabled = True

            base_fields = ['nome_pessoal','contato_pessoal','endereco_pessoal']
            if can_view_obteve and 'obteve_contato_pessoal' in self.fields:
                base_fields.append('obteve_contato_pessoal')

            if venda_gerada and not pode_editar_numeros:
                _disable(*base_fields)

    def clean_contato_pessoal(self):
        contato = self.cleaned_data.get('contato_pessoal')
        if contato:
            contato = contato.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
            if not contato.isdigit():
                raise forms.ValidationError("Contato deve conter apenas números.")
            if len(contato) < 10 or len(contato) > 11:
                raise forms.ValidationError("Contato deve ter entre 10 e 11 dígitos.")
        return contato
        
    def save(self, commit=True):
        self.instance.nome = self.cleaned_data.get('nome_pessoal')
        self.instance.contato = self.cleaned_data.get('contato_pessoal')
        self.instance.endereco = self.cleaned_data.get('endereco_pessoal')
        if 'obteve_contato_pessoal' in self.cleaned_data:
            novo_status = self.cleaned_data.get('obteve_contato_pessoal')
            if novo_status not in (None, ""):
                self.instance.obteve_contato = novo_status
        return super().save(commit=commit)

class InformacaoPessoalEditForm(forms.ModelForm):
    nome_pessoal = forms.CharField(label='Nome', required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    contato_pessoal = forms.CharField(label='Contato', required=False, widget=forms.TextInput(attrs={'class': 'form-control tel'}))
    endereco_pessoal = forms.CharField(label='Endereço', required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    obteve_contato_pessoal = forms.TypedChoiceField(
        label='Obteve Contato',
        required=False,
        choices=[('', '---------'), ('True', 'Sim'), ('False', 'Não')],
        coerce=lambda value: True if value in (True, 'True', 1, '1') else (False if value in (False, 'False', 0, '0') else None),
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    class Meta:
        model = InformacaoPessoal
        fields = '__all__'
        exclude = ['cliente', 'loja', 'nome', 'contato', 'endereco', 'obteve_contato']
        
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        can_view_obteve = user_can_manage_obteve_contato(user)
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.disabled = True
        if can_view_obteve and self.instance and self.instance.pk and 'obteve_contato_pessoal' in self.fields:
            current = self.instance.obteve_contato
            if current is True:
                self.fields['obteve_contato_pessoal'].initial = 'True'
            elif current is False:
                self.fields['obteve_contato_pessoal'].initial = 'False'
            else:
                self.fields['obteve_contato_pessoal'].initial = 'False'
        else:
            self.fields.pop('obteve_contato_pessoal', None)
        
    def save(self, commit=True):
        self.instance.nome = self.cleaned_data.get('nome_pessoal')
        self.instance.contato = self.cleaned_data.get('contato_pessoal')
        self.instance.endereco = self.cleaned_data.get('endereco_pessoal')
        if 'obteve_contato_pessoal' in self.cleaned_data:
            novo_status = self.cleaned_data.get('obteve_contato_pessoal')
            if novo_status not in (None, ""):
                self.instance.obteve_contato = novo_status
        return super().save(commit=commit)

    def clean_contato_pessoal(self):
        contato = self.cleaned_data.get('contato_pessoal')
        if contato:
            contato = contato.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
            if not contato.isdigit():
                raise forms.ValidationError("Contato deve conter apenas números.")
            if len(contato) < 10 or len(contato) > 11:
                raise forms.ValidationError("Contato deve ter entre 10 e 11 dígitos.")
        return contato



class NumeroParcelasChoicesMixin:
    """Popula as options do select de numero_parcelas no servidor.

    `AnaliseCreditoCliente.numero_parcelas` é um CharField sem `choices`, então
    o widget `forms.Select` sairia sem nenhuma option e dependeria totalmente do
    JS para ser preenchido. Sempre incluímos a option do valor já salvo — mesmo
    que não exista mais em `Parcelamento` — para o campo não voltar vazio no
    POST e derrubar o save/aprovação com "Este campo é obrigatório".
    """

    def _produto_em_edicao(self):
        """Produto considerado no momento: o enviado no POST ou o já salvo."""
        if self.is_bound:
            produto_id = self.data.get(self.add_prefix('produto'))
            if produto_id:
                return Produto.objects.filter(pk=produto_id).select_related('marca').first()
        if self.instance and self.instance.produto_id:
            return self.instance.produto
        return None

    def _valor_atual_numero_parcelas(self):
        """Valor de numero_parcelas que precisa sobreviver ao round-trip."""
        if self.is_bound:
            valor = self.data.get(self.add_prefix('numero_parcelas'))
            if valor:
                return str(valor).strip()
        if self.instance and self.instance.numero_parcelas:
            return str(self.instance.numero_parcelas).strip()
        return ''

    def _montar_choices_numero_parcelas(self):
        """Renderiza as options de numero_parcelas no servidor.

        O JS de form_cliente.html continua reconstruindo a lista quando o
        usuário troca de produto/marca; aqui garantimos que a option do valor
        salvo sempre exista, para o campo nunca voltar vazio no POST.
        """
        campo = self.fields.get('numero_parcelas')
        if campo is None:
            return

        produto = self._produto_em_edicao()
        marca_id = getattr(produto, 'marca_id', None)

        qtds = []
        if marca_id:
            qtds = list(
                Parcelamento.objects
                .filter(marca_id=marca_id)
                .order_by('qtd_vezes')
                .values_list('qtd_vezes', flat=True)
            )

        choices = [('', '---------')]
        choices += [(str(q), f'{q}x') for q in qtds]

        # Mantém o valor já salvo mesmo que não exista mais em Parcelamento,
        # senão o campo é silenciosamente zerado e o save/aprovação quebra.
        valor_atual = self._valor_atual_numero_parcelas()
        if valor_atual and valor_atual not in [c[0] for c in choices]:
            choices.append((valor_atual, f'{valor_atual}x (parcelamento não cadastrado)'))

        campo.widget.choices = choices


class AnaliseCreditoClienteForm(NumeroParcelasChoicesMixin, forms.ModelForm):
    produto = ProdutoChoiceField(
        queryset=Produto.objects.filter(ativo=True).select_related('marca'),
        widget=Select2Widget(attrs={'class': 'form-control'}),
        label='Produto'
    )
    
    analise_online = forms.TypedChoiceField(
        required=False,
        choices=[('False', 'Não'), ('True', 'Sim')],
        coerce=lambda v: v == 'True',
        label='Análise Online',
        widget=forms.Select(attrs={'class': 'form-control'}),
        initial='False',
    )
    
    entrada_informada = forms.DecimalField(
        required=False,
        min_value=0,
        label='Entrada',
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': '0,00'}),
        help_text='Para iPhone: valor de entrada (deve ser maior ou igual à entrada mínima do produto)',
    )

    segunda_compra = forms.TypedChoiceField(
        required=False,
        choices=[('False', 'Não'), ('True', 'Sim')],
        coerce=lambda v: v == 'True',
        label='É a segunda compra do cliente conosco?',
        widget=forms.Select(attrs={'class': 'form-control'}),
        initial='False',
    )

    comodato = forms.TypedChoiceField(
        required=False,
        choices=[('False', 'Não'), ('True', 'Sim')],
        coerce=lambda v: v == 'True',
        label='Aparelho de comodato?',
        help_text='Opcional. Venda de comodato não tem repasse ao lojista (tudo fica com a IPX).',
        widget=forms.Select(attrs={'class': 'form-control'}),
        initial='False',
    )

    # Opção de preço do produto (id). Opcional: ausente = a principal (produto novo/alterado) ou a
    # já gravada (produto inalterado). Resolvida e congelada na análise por
    # `vendas/services/opcao_preco.py`; não é campo do Meta porque a gravação é feita no `save`.
    opcao_preco = forms.IntegerField(required=False, label='Opção de preço', widget=forms.HiddenInput)

    class Meta:
        model = AnaliseCreditoCliente
        # removido 'observacao' do formulário para não ser preenchido pelo vendedor
        fields = ['produto', 'data_pagamento', 'numero_parcelas', 'entrada_informada', 'analise_online', 'comodato', 'segunda_compra', 'numero_autenticador']
        widgets = {
            'data_pagamento': forms.Select(attrs={'class': 'form-control'}),
            'numero_parcelas': forms.Select(attrs={'class': 'form-control', 'id': 'id_numero_parcelas'}),
            'numero_autenticador': Select2Widget(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        loja = kwargs.pop('loja', None)
        super().__init__(*args, **kwargs)

        # Determinar a loja: pode vir como parâmetro ou do user.loja
        if not loja and user and hasattr(user, 'loja'):
            loja = user.loja
        loja = normalize_loja(loja)
        self._loja = loja

        # Verificar se o usuário é analista ou administrador
        is_analista_or_admin = False
        if user:
            is_analista_or_admin = (
                user.is_superuser
                or user.groups.filter(name__in=['ANALISTA', 'ADMINISTRADOR']).exists()
            )

        # Campo numero_autenticador: visível e editável somente para ANALISTA/ADMINISTRADOR
        if not is_analista_or_admin:
            del self.fields['numero_autenticador']
        else:
            qs = NumeroAutenticador.objects.filter(ativo=True)
            if loja:
                qs = qs.filter(loja=loja)
            self.fields['numero_autenticador'].queryset = qs
            self.fields['numero_autenticador'].required = False
            self.fields['numero_autenticador'].label = 'Número Autenticador'

        # Filtrar produtos baseado na loja
        if loja:
            produtos_qs = loja.produtos_permitidos_qs(require_stock=False)
            if self.instance and self.instance.produto_id:
                allowed_ids = list(produtos_qs.values_list('pk', flat=True))
                allowed_ids.append(self.instance.produto_id)
                produtos_qs = Produto.objects.filter(pk__in=set(allowed_ids))
            self.fields['produto'].queryset = produtos_qs

        # entrada_informada: ocultar via atributo CSS (JS controla visibilidade por produto)
        if 'entrada_informada' in self.fields:
            self.fields['entrada_informada'].widget.attrs['data-iphone-only'] = 'true'

        # O campo 'observacao' foi removido do formulário de vendedor; analistas
        # que precisarem registrar observação devem utilizar a interface de aprovação.

        self.fields['data_pagamento'].required = True
        self.fields['numero_parcelas'].required = True

        # O modelo guarda numero_parcelas como CharField sem choices, então o
        # Select sairia vazio e dependeria 100% do JS para ser populado. Quando
        # o valor salvo não existe mais em Parcelamento (marca sem cadastro,
        # produto sem marca, parcelamento legado como 4x/8x), o JS zerava o
        # campo e o POST voltava vazio -> "Este campo é obrigatório".
        self._montar_choices_numero_parcelas()

        if self.instance and self.instance.pk:
            # Verifica se o usuário é analista
            is_analista = user and user.groups.filter(name='ANALISTA').exists()

            # Verifica se a venda já foi gerada
            venda_gerada = self.instance.venda is not None

            if user and not user.has_perm('vendas.change_status_analise') and not is_analista:
                # if self.instance.status == 'EA':
                self.fields['produto'].disabled = True
                self.fields['numero_parcelas'].disabled = True
                self.fields['analise_online'].disabled = True

            # Comodato muda o repasse da venda: na edição só ANALISTA/ADMINISTRADOR (ou quem
            # edita venda finalizada) altera; a venda já gerada acompanha (AnaliseCreditoCliente.save).
            pode_comodato = user_is_analista_or_admin(user) or (
                user is not None and user.has_perm('vendas.can_edit_finished_sale')
            )
            self.fields['comodato'].disabled = not pode_comodato

            # Se a venda foi gerada, analistas e usuários com permissão específica podem editar
            if venda_gerada:
                if not (is_analista or user.has_perm('vendas.can_edit_finished_sale')):
                    self.fields['produto'].disabled = True
                    self.fields['numero_parcelas'].disabled = True
                    self.fields['analise_online'].disabled = True
            # Se a venda não foi gerada, analistas podem editar tudo
            elif not venda_gerada and is_analista:
                # Analistas podem editar tudo antes da venda ser gerada
                self.fields['produto'].disabled = False
                self.fields['numero_parcelas'].disabled = False
                self.fields['data_pagamento'].disabled = False
                self.fields['analise_online'].disabled = False

        # A opção acompanha o produto: quem não pode trocar o produto não troca a opção.
        self.fields['opcao_preco'].initial = self.instance.opcao_preco_id if self.instance else None
        self.fields['opcao_preco'].disabled = self.fields['produto'].disabled
        self._opcao_resolvida = None
    
    def clean(self):
        cleaned_data = super().clean()
        produto = cleaned_data.get('produto')
        loja = getattr(self, '_loja', None)

        if loja and produto:
            allowed_qs = loja.produtos_permitidos_qs(require_stock=False)
            if self.instance and self.instance.produto_id:
                allowed_ids = list(allowed_qs.values_list('pk', flat=True))
                allowed_ids.append(self.instance.produto_id)
                allowed_qs = Produto.objects.filter(pk__in=set(allowed_ids))
            if not allowed_qs.filter(pk=produto.pk).exists():
                self.add_error('produto', 'Este modelo nao esta liberado para esta loja.')

        if produto and 'produto' not in self.errors:
            self._resolver_opcao_preco(cleaned_data, produto)
        return cleaned_data

    def _resolver_opcao_preco(self, cleaned_data, produto):
        """Opção de preço da análise e trava da entrada em [mínima, preço] da opção.

        Na edição a trava só roda quando produto, opção ou entrada mudam, para não bloquear a
        edição de outros campos numa solicitação antiga.
        """
        atual = self.instance if self.instance.pk else None
        alterados = set(self.changed_data)
        opcao_id = cleaned_data.get('opcao_preco')
        if atual is not None and 'produto' in alterados and opcao_id == atual.opcao_preco_id:
            opcao_id = None  # a opção gravada é do produto anterior: vale a principal do novo
        try:
            opcao = resolver_opcao_da_analise(produto, opcao_id, atual)
        except ErroDeCampo as erro:
            self.add_error(erro.campo, erro.mensagem)
            return
        self._opcao_resolvida = opcao

        if atual is not None and not alterados & {'produto', 'opcao_preco', 'entrada_informada'}:
            return
        simulada = copy.copy(atual) if atual is not None else AnaliseCreditoCliente()
        simulada.produto = produto
        congelar_opcao(simulada, opcao)
        valor, entrada_minima = preco_da_analise(simulada)
        try:
            validar_entrada_da_opcao(cleaned_data.get('entrada_informada'), valor, entrada_minima)
        except ErroDeCampo as erro:
            self.add_error(erro.campo, erro.mensagem)

    def save(self, commit=True):
        """Congela na análise a opção escolhida (preço e entrada mínima) antes de gravar."""
        congelar_opcao(self.instance, self._opcao_resolvida)
        return super().save(commit=commit)
class AnaliseCreditoClienteImeiForm(NumeroParcelasChoicesMixin, forms.ModelForm):
    produto = ProdutoChoiceField(
        queryset=Produto.objects.filter(ativo=True),
        widget=Select2Widget(attrs={'class': 'form-control'}),
        label='Produto'
    )
    class Meta:
        model = AnaliseCreditoCliente
        # removido 'observacao' também do formulário de IMEI informado
        fields = ['produto', 'data_pagamento', 'numero_parcelas', 'imei']
        widgets = {
            'data_pagamento': forms.Select(attrs={'class': 'form-control'}),
            'numero_parcelas': forms.Select(attrs={'class': 'form-control'}),
            'imei': EstoqueImeiSelectWidget(
                max_results=10,
                attrs={
                    'class': 'form-control',
                    'data-minimum-input-length': '0',
                    'data-placeholder': 'Selecione um IMEI',
                    'data-allow-clear': 'true',
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        loja = kwargs.pop('loja', None)
        super().__init__(*args, **kwargs)

        if not loja and user and hasattr(user, 'loja'):
            loja = user.loja

        loja = normalize_loja(loja)
        if loja:
            produtos_qs = loja.produtos_permitidos_qs(require_stock=False)
            if self.instance and self.instance.produto_id:
                allowed_ids = list(produtos_qs.values_list('pk', flat=True))
                allowed_ids.append(self.instance.produto_id)
                produtos_qs = Produto.objects.filter(pk__in=set(allowed_ids))
            self.fields['produto'].queryset = produtos_qs

        # Sem choices no modelo, o select de parcelas sairia vazio na tela.
        self._montar_choices_numero_parcelas()

        # Desabilita todos os campos, exceto 'imei'
        for field_name in ['produto', 'data_pagamento', 'numero_parcelas']:
            self.fields[field_name].disabled = True
        # 'imei' permanece habilitado



CAMPOS_ARQUIVO_COMPROVANTES = (
    'documento_identificacao_frente',
    'documento_identificacao_verso',
    'comprovante_residencia',
    'consulta_serasa',
    'consulta_serasa_2',
    'foto_cliente',
)


class PreservaArquivosComprovantesMixin:
    def save(self, commit=True):
        arquivos_atuais = {}
        if self.instance and self.instance.pk:
            for field_name in CAMPOS_ARQUIVO_COMPROVANTES:
                arquivo_atual = getattr(self.instance, field_name, None)
                if arquivo_atual and field_name not in self.files:
                    arquivos_atuais[field_name] = arquivo_atual

        instance = super().save(commit=False)
        for field_name, arquivo_atual in arquivos_atuais.items():
            setattr(instance, field_name, arquivo_atual)

        if commit:
            instance.save()
            self.save_m2m()

        return instance


class ComprovantesClienteForm(PreservaArquivosComprovantesMixin, forms.ModelForm):
    restricao = forms.ChoiceField(
        label='Restrição',
        required=None,
        widget=forms.Select(attrs={'class': 'form-control'}),
        choices=[(True, 'Com Restrição'), (False, 'Sem Restrição')]
    )
    class Meta:
        model = ComprovantesCliente
        exclude = ['cliente', 'loja']
        widgets = {
            'documento_identificacao_frente': forms.FileInput(attrs={'class': 'form-control'}),
            'documento_identificacao_frente_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'documento_identificacao_verso': forms.FileInput(attrs={'class': 'form-control'}),
            'documento_identificacao_verso_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'comprovante_residencia': forms.FileInput(attrs={'class': 'form-control'}),
            'comprovante_residencia_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'consulta_serasa': forms.FileInput(attrs={'class': 'form-control'}),
            'consulta_serasa_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'consulta_serasa_2': forms.FileInput(attrs={'class': 'form-control'}),
            'consulta_serasa_2_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'foto_cliente': forms.FileInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'documento_identificacao_frente': 'Documento de Identificação Frente*',
            'documento_identificacao_frente_analise': 'Análise Documento de Identificação Frente',
            'documento_identificacao_verso': 'Documento de Identificação Verso*',
            'documento_identificacao_verso_analise': 'Análise Documento de Identificação Verso',
            'comprovante_residencia': 'Comprovante de Residência*',
            'comprovante_residencia_analise': 'Análise Comprovante de Residência',
            'consulta_serasa': 'Consulta Serasa',
            'consulta_serasa_analise': 'Análise Consulta Serasa',
            'consulta_serasa_2': 'Consulta Serasa 2',
            'consulta_serasa_2_analise': 'Análise Consulta Serasa 2',
            'restricao': 'Restrição',
            'foto_cliente': 'Foto do Cliente*',
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        # Se não tiver permissão para alterar status de análise E não tiver permissão para visualizar consulta Serasa
        if not (user and (user.has_perm('vendas.change_status_analise') or user.has_perm('vendas.view_consulta_serasa'))):
            self.fields.pop('consulta_serasa', None)
            self.fields.pop('consulta_serasa_analise', None)
            self.fields.pop('consulta_serasa_2', None)
            self.fields.pop('consulta_serasa_2_analise', None)
            self.fields.pop('restricao', None)

        # 1) Se não tiver permissão, remove todos os campos que terminam em "_analise"
        if not (user and user.has_perm('vendas.view_all_analise_credito')):
            for name in list(self.fields):
                if name.endswith('_analise'):
                    self.fields.pop(name)

        # 2) Inicializa as checkboxes (se elas existirem)
        for analise_field in (
            'documento_identificacao_frente_analise',
            'documento_identificacao_verso_analise',
            'comprovante_residencia_analise',
            'consulta_serasa_analise',
            'consulta_serasa_2_analise',
            'restricao',
        ):
            if analise_field in self.fields:
                self.fields[analise_field].initial = False

        # 3) Torna obrigatórios todos os outros campos (mesmo lógica que você já tinha)
        exceptions = {
            'consulta_serasa',
            'consulta_serasa_analise',
            'consulta_serasa_2',
            'consulta_serasa_2_analise',
            'documento_identificacao_frente_analise',
            'documento_identificacao_verso_analise',
            'comprovante_residencia_analise',
            'restricao',
        }
        analise_online_raw = self.data.get('analise_online') if self.data else None
        analise_online = str(analise_online_raw).strip().lower() in ('true', '1', 'on', 'yes')
        if not analise_online:
            exceptions.add('comprovante_residencia')
        for name, field in self.fields.items():
            if name not in exceptions:
                field.required = True

        if self.instance and self.instance.pk:
            is_analista = bool(user and user.groups.filter(name='ANALISTA').exists())
            ac = getattr(self.instance.cliente, 'analise_credito', None)
            venda_gerada = bool(ac and ac.venda)
            status_em_analise = bool(ac and ac.status == 'EA')
            can_edit_finished = bool(
                user and (is_analista or user.has_perm('vendas.can_edit_finished_sale'))
            )
            can_change_status = bool(user and user.has_perm('vendas.change_status_analise'))

            def _disable(*names):
                for n in names:
                    if n in self.fields:
                        self.fields[n].disabled = True

            if venda_gerada and not can_edit_finished:
                _disable('documento_identificacao_frente','documento_identificacao_verso','comprovante_residencia','consulta_serasa','consulta_serasa_2','foto_cliente')
            elif not status_em_analise and not (is_analista or can_change_status):
                _disable('documento_identificacao_frente','documento_identificacao_verso','comprovante_residencia','consulta_serasa','consulta_serasa_2','foto_cliente')
                    
                    
class ComprovantesClienteEditForm(PreservaArquivosComprovantesMixin, forms.ModelForm):
    restricao = forms.ChoiceField(
        label='Restrição',
        required=None,
        widget=forms.Select(attrs={'class': 'form-control'}),
        choices=[(True, 'Com Restrição'), (False, 'Sem Restrição')]
    )
    class Meta:
        model = ComprovantesCliente
        exclude = ['cliente', 'loja']
        widgets = {
            'documento_identificacao_frente': forms.FileInput(attrs={'class': 'form-control'}),
            'documento_identificacao_frente_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'documento_identificacao_verso': forms.FileInput(attrs={'class': 'form-control'}),
            'documento_identificacao_verso_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'comprovante_residencia': forms.FileInput(attrs={'class': 'form-control'}),
            'comprovante_residencia_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'consulta_serasa': forms.FileInput(attrs={'class': 'form-control'}),
            'consulta_serasa_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'consulta_serasa_2': forms.FileInput(attrs={'class': 'form-control'}),
            'consulta_serasa_2_analise': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'foto_cliente': forms.FileInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'documento_identificacao_frente': 'Documento de Identificação Frente*',
            'documento_identificacao_frente_analise': 'Análise Documento de Identificação Frente',
            'documento_identificacao_verso': 'Documento de Identificação Verso*',
            'documento_identificacao_verso_analise': 'Análise Documento de Identificação Verso',
            'comprovante_residencia': 'Comprovante de Residência*',
            'comprovante_residencia_analise': 'Análise Comprovante de Residência',
            'consulta_serasa': 'Consulta Serasa',
            'consulta_serasa_analise': 'Análise Consulta Serasa',
            'consulta_serasa_2': 'Consulta Serasa 2',
            'consulta_serasa_2_analise': 'Análise Consulta Serasa 2',
            'restricao': 'Restrição',
            'foto_cliente': 'Foto do Cliente*',
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        # Se não tiver permissão para alterar status de análise E não tiver permissão para visualizar consulta Serasa
        if not (user and (user.has_perm('vendas.change_status_analise') or user.has_perm('vendas.view_consulta_serasa'))):
            self.fields.pop('consulta_serasa', None)
            self.fields.pop('consulta_serasa_analise', None)
            self.fields.pop('consulta_serasa_2', None)
            self.fields.pop('consulta_serasa_2_analise', None)
            self.fields.pop('restricao', None)

        # 1) Se não tiver permissão, remove todos os campos que terminam em "_analise"
        if not (user and user.has_perm('vendas.view_all_analise_credito')):
            for name in list(self.fields):
                if name.endswith('_analise'):
                    self.fields.pop(name)

        # 2) Inicializa as checkboxes (se elas existirem)
        for analise_field in (
            'documento_identificacao_frente_analise',
            'documento_identificacao_verso_analise',
            'comprovante_residencia_analise',
            'consulta_serasa_analise',
            'consulta_serasa_2_analise',
            'restricao',
        ):
            if analise_field in self.fields:
                self.fields[analise_field].initial = False

        # 3) Torna obrigatórios todos os outros campos (mesmo lógica que você já tinha)
        exceptions = {
            'consulta_serasa',
            'consulta_serasa_analise',
            'consulta_serasa_2',
            'consulta_serasa_2_analise',
            'documento_identificacao_frente_analise',
            'documento_identificacao_verso_analise',
            'comprovante_residencia_analise',
            'restricao',
        }
        analise_online_raw = self.data.get('analise_online') if self.data else None
        analise_online = str(analise_online_raw).strip().lower() in ('true', '1', 'on', 'yes')
        if not analise_online:
            exceptions.add('comprovante_residencia')
        for name, field in self.fields.items():
            if name not in exceptions:
                field.required = True

        if self.instance and self.instance.pk:
            if user and not user.has_perm('vendas.change_status_analise'):
                self.fields['documento_identificacao_frente'].disabled = True
                self.fields['documento_identificacao_verso'].disabled = True
                self.fields['comprovante_residencia'].disabled = True
                self.fields['foto_cliente'].disabled = True

            if user and not user.has_perm('vendas.can_edit_finished_sale'):
                if self.instance.cliente.analise_credito and not self.instance.cliente.analise_credito.status == 'EA':
                    self.fields['documento_identificacao_frente'].disabled = True
                    self.fields['documento_identificacao_verso'].disabled = True
                    self.fields['comprovante_residencia'].disabled = True
                    self.fields['consulta_serasa'].disabled = True
                    if 'consulta_serasa_2' in self.fields:
                        self.fields['consulta_serasa_2'].disabled = True
                    self.fields['foto_cliente'].disabled = True
                    
                    
class EnderecoForm(forms.ModelForm):
    class Meta:
        model = Endereco
        fields = '__all__'
        exclude = ['loja']
        widgets = {
            'cep': forms.TextInput(attrs={'class': 'form-control'}),
            'bairro': forms.TextInput(attrs={'class': 'form-control'}),
            'cidade': forms.TextInput(attrs={'class': 'form-control'}),
            'endereco': forms.TextInput(attrs={'class': 'form-control'}),
            'numero': forms.TextInput(attrs={'class': 'form-control'}),
            'complemento': forms.TextInput(attrs={'class': 'form-control'}),
        }



class NumeroAutenticadorForm(forms.ModelForm):
    class Meta:
        model = NumeroAutenticador
        fields = ['numero', 'descricao', 'ativo']
        widgets = {
            'numero': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '(00) 00000-0000',
                'maxlength': '16',
                'id': 'id_numero_autenticador_tel',
            }),
            'descricao': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ex: WhatsApp principal'}),
            'ativo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
        labels = {
            'numero': 'Número de Telefone',
            'descricao': 'Descrição',
            'ativo': 'Ativo',
        }

    def __init__(self, *args, disabled=False, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if disabled:
            for field in self.fields.values():
                field.widget.attrs['disabled'] = True

    def clean_numero(self):
        numero = self.cleaned_data.get('numero', '')
        # Remove máscara, mantém somente dígitos
        digits = ''.join(filter(str.isdigit, numero))
        if len(digits) < 10 or len(digits) > 11:
            raise forms.ValidationError('Informe um número de telefone válido com DDD (10 ou 11 dígitos).')
        return numero

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.user:
            if not instance.pk:
                instance.criado_por = self.user
            instance.modificado_por = self.user
        if commit:
            instance.save()
        return instance



    
class VendaForm(forms.ModelForm):
    class Meta:
        model = Venda
        fields = '__all__'
        exclude = ['loja','criado_por', 'modificado_por', 'caixa', 'produtos']

        widgets = {
            'cliente': forms.Select(attrs={'class': 'form-control'}),
            'vendedor': forms.Select(attrs={'class': 'form-control'}),
            'observacao': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }
        labels = {
            'cliente': 'Cliente*',
            'vendedor': 'Vendedor*',
            'observacao': 'Observação',
        }

    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs) 
        # if loja:
            # self.fields['cliente'].queryset = Cliente.objects.filter(loja=loja)
            # self.fields['vendedor'].queryset = Loja.objects.get(id=loja).usuarios.all()
        # if user:
        #     self.fields['vendedor'].initial = user


class VendaDocumentosForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = getattr(self, 'instance', None)
        if instance and instance.pk and not instance.tem_iphone:
            self.fields.pop('imagem_imei', None)

    class Meta:
        model = Venda
        # A foto do cliente não é mais exigida na venda gerada (há assinatura
        # digital do contrato). O IMEI só aparece para aparelhos iPhone (removido
        # dinamicamente no __init__ quando a venda não tem iPhone).
        fields = ['documento_assinado', 'imagem_imei']
        widgets = {
            'documento_assinado': forms.FileInput(attrs={'class': 'form-control', 'accept': '.pdf,.doc,.docx,.jpg,.jpeg,.png'}),
            'imagem_imei': forms.FileInput(attrs={'class': 'form-control', 'accept': '.jpg,.jpeg,.png'}),
        }
        labels = {
            'documento_assinado': 'Documento Assinado',
            'imagem_imei': 'Imagem do IMEI (iPhone)',
        }


class ProdutoSelectWidget(HeavySelect2Widget):
    data_view = 'vendas:produtos_ajax'


class ProdutoVendaForm(forms.ModelForm):
    valor_total = forms.DecimalField(label='Valor Total', disabled=True, required=False, widget=forms.NumberInput(attrs={'class': 'form-control', 'readonly': 'readonly', 'width': '100%'}))
    imei = forms.ModelChoiceField(
        queryset=EstoqueImei.objects.filter(vendido=False),
        label='imei',
        required=False,
        widget=EstoqueImeiSelectWidget(
            max_results=10,
            attrs={
                'class': 'form-control',
                'data-minimum-input-length': '0',
                'data-placeholder': 'Selecione um IMEI',
                'data-allow-clear': 'true',
            }
        )
    )
    produto = forms.ModelChoiceField(
        queryset=Produto.objects.filter(ativo=True),
        label="Produto",
        widget=ProdutoSelectWidget(
            max_results=10,
            attrs={
                'class': 'form-control',
                'data-minimum-input-length': '0',
                'data-placeholder': 'Selecione um produto',
                'data-allow-clear': 'true',
            },
        )
    )

    class Meta:
        model = ProdutoVenda
        fields = '__all__'
        exclude = ['loja', 'venda']
        widgets = {
            'valor_unitario': forms.TextInput(attrs={'class': 'form-control money'}),
            'quantidade': forms.NumberInput(attrs={'class': 'form-control'}),
            'valor_desconto': forms.TextInput(attrs={'class': 'form-control money'}),
        }
        labels = {
            'valor_unitario': 'Valor*',
            'valor_desconto': 'Desconto*',
            'quantidade': 'Quantidade*', 
            'produto': 'Produto*',
        }
    
    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        super().__init__(*args, **kwargs)
        loja = normalize_loja(loja)
        self._loja = loja
        if loja:
            produtos_query = loja.produtos_permitidos_qs(require_stock=True)
        else:
            produtos_query = Produto.objects.none()
        
        self.fields['produto'].queryset = produtos_query
        self.fields['imei'].queryset = EstoqueImei.objects.filter(vendido=False, cancelado=False)

    def clean(self):
        cleaned_data = super().clean()
        produto = cleaned_data.get('produto')
        loja = getattr(self, '_loja', None)

        if loja and produto:
            allowed_qs = loja.produtos_permitidos_qs(require_stock=False)
            if self.instance and self.instance.produto_id:
                allowed_ids = list(allowed_qs.values_list('pk', flat=True))
                allowed_ids.append(self.instance.produto_id)
                allowed_qs = Produto.objects.filter(pk__in=set(allowed_ids))
            if not allowed_qs.filter(pk=produto.pk).exists():
                self.add_error('produto', 'Este modelo nao esta liberado para esta loja.')

        return cleaned_data
        
        
class ProdutoVendaEditForm(forms.ModelForm):
    valor_total = forms.DecimalField(
        label='Valor Total',
        disabled=True,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control money', 'readonly': 'readonly'})
    )
    # quero apenas o produto que está na venda
    produto = forms.ModelChoiceField(
        queryset=None,
        label="Produto",
    )

    class Meta:
        model = ProdutoVenda
        fields = '__all__'
        exclude = ['loja', 'venda']
        widgets = {
            'valor_unitario': forms.TextInput(attrs={'class': 'form-control money'}),
            'quantidade': forms.NumberInput(attrs={'class': 'form-control'}),
            'valor_desconto': forms.TextInput(attrs={'class': 'form-control money'}),
            'imei': EstoqueImeiSelectWidgetEdit(
                max_results=10,
                attrs={
                    'class': 'form-control',
                    'data-minimum-input-length': '0',
                    'data-placeholder': 'Selecione um IMEI',
                    'data-allow-clear': 'true',
                }
            )
        }
        labels = {
            'valor_unitario': 'Valor*',
            'valor_desconto': 'Desconto*',
            'quantidade': 'Quantidade*', 
            'produto': 'Produto*',
        }
    
    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        super().__init__(*args, **kwargs)
        self.fields['produto'].queryset = Produto.objects.filter(loja=loja).filter(id=self.instance.produto.id)


class VendaEdicaoEspecialForm(forms.ModelForm):
    class Meta:
        model = Venda
        fields = []


class ProdutoVendaEdicaoEspecialForm(forms.ModelForm):
    produto = ProdutoChoiceField(
        queryset=Produto.objects.filter(ativo=True),
        widget=Select2Widget(attrs={'class': 'form-control'}),
        label="Produto",
    )
    imei = forms.CharField(
        required=False,
        label='imei',
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )

    class Meta:
        model = ProdutoVenda
        fields = ['produto', 'imei']

    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        super().__init__(*args, **kwargs)
        loja = normalize_loja(loja)
        if loja:
            produtos_query = loja.produtos_permitidos_qs(require_stock=False)
            if self.instance and self.instance.produto_id:
                allowed_ids = list(produtos_query.values_list('pk', flat=True))
                allowed_ids.append(self.instance.produto_id)
                produtos_query = Produto.objects.filter(pk__in=set(allowed_ids))
            self.fields['produto'].queryset = produtos_query


class PagamentoEdicaoEspecialForm(forms.ModelForm):
    PARCELAS_CHOICES = (
        (4, '4x'),
        (6, '6x'),
        (8, '8x'),
        (10, '10x'),
        (12, '12x'),
        (14, '14x'),
    )

    parcelas = forms.ChoiceField(
        choices=PARCELAS_CHOICES,
        required=False,
        widget=forms.Select(attrs={'class': 'form-control'})
    )

    class Meta:
        model = Pagamento
        fields = ['parcelas']

    def clean_parcelas(self):
        parcelas = self.cleaned_data.get('parcelas')
        if parcelas in (None, ''):
            return self.instance.parcelas
        try:
            return int(parcelas)
        except (TypeError, ValueError):
            return self.instance.parcelas


class PagamentoForm(forms.ModelForm):
    valor_parcela = forms.DecimalField(label='Valor Parcela', disabled=True, required=False, widget=forms.NumberInput(attrs={'class': 'form-control', 'readonly': 'readonly'}))
    class Meta:
        model = Pagamento
        fields = '__all__'
        exclude = ['venda', 'loja']
        widgets = {
            'tipo_pagamento': forms.Select(attrs={'class': 'form-control'}),
            'valor': forms.TextInput(attrs={'class': 'form-control money'}),
            'parcelas': forms.NumberInput(attrs={'class': 'form-control'}),
            'data_primeira_parcela': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'date'}),
        }
        labels = {
            'tipo_pagamento': 'Tipo de Pagamento*',
            'valor': 'Valor*',
            'parcelas': 'Parcelas*',
            'data_primeira_parcela': 'Data Primeira Parcela*',
        }

    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        super().__init__(*args, **kwargs)
        if loja:
            self.fields['tipo_pagamento'].queryset = TipoPagamento.objects.filter(loja=loja)
            # ajustar data da primeira parcela para o padrao yyyy-MM-dd
            self.fields['data_primeira_parcela'].widget.format = '%Y-%m-%d'

        

FormaPagamentoFormSet = forms.inlineformset_factory(Venda, Pagamento, form=PagamentoForm, extra=1, can_delete=False)
ProdutoVendaFormSet = forms.inlineformset_factory(Venda, ProdutoVenda, form=ProdutoVendaForm, extra=1, can_delete=False)

FormaPagamentoEditFormSet = forms.inlineformset_factory(Venda, Pagamento, form=PagamentoForm, extra=0, can_delete=True)
ProdutoVendaEditFormSet = forms.inlineformset_factory(Venda, ProdutoVenda, form=ProdutoVendaEditForm, extra=0, can_delete=True)
FormaPagamentoEdicaoEspecialFormSet = forms.inlineformset_factory(
    Venda, Pagamento, form=PagamentoEdicaoEspecialForm, extra=0, can_delete=False
)
ProdutoVendaEdicaoEspecialFormSet = forms.inlineformset_factory(
    Venda, ProdutoVenda, form=ProdutoVendaEdicaoEspecialForm, extra=0, can_delete=False
)


class UsuarioSelectWidget(ModelSelect2MultipleWidget):
    search_fields = [
        'username__icontains', 
        'first_name__icontains', 
        'last_name__icontains'
    ]
    

class LojaForm(forms.ModelForm):
    class ProdutoPermitidoField(forms.ModelMultipleChoiceField):
        def label_from_instance(self, obj):
            return f"{obj.nome} - {obj.codigo}"

    usuarios = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        widget=UsuarioSelectWidget(attrs={'class': 'form-control'}),
        required=False
    )

    gerentes = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        widget=UsuarioSelectWidget(attrs={'class': 'form-control'}),
        required=False
    )

    produtos_bloqueados = ProdutoPermitidoField(
        queryset=Produto.objects.filter(ativo=True),
        widget=Select2MultipleWidget(attrs={'class': 'form-control'}),
        required=False,
        help_text='Selecione apenas os modelos que NAO podem ser vendidos nesta loja.',
    )

    class Meta:
        model = Loja
        # porcentagem_desconto_{4,6,8,10} ficam de fora: nenhum cálculo os lê.
        # O desconto aplicado na venda vem de Parcelamento.porcentagem_desconto.
        exclude = [
            'porcentagem_desconto_4',
            'porcentagem_desconto_6',
            'porcentagem_desconto_8',
            'porcentagem_desconto_10',
            # Sem uso no sistema: ficam no banco, fora do formulário.
            'inscricao_estadual',
            'meta_vendas_diaria',
            'meta_vendas_mensal',
            'entrada_caixa_diaria',
        ]

        widgets = {
            'telefone': forms.TextInput(attrs={'class': 'form-control tel'}),
            'porcentagem_desconto': forms.NumberInput(attrs={'class': 'form-control money'}),
        }        

    def __init__(self, *args, **kwargs):
        user_loja_id = kwargs.pop('user_loja', None)
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        if user_loja_id:
            self.fields['loja'].initial = Loja.objects.get(id=user_loja_id)

        # Na edicao da loja, mostrar todos os modelos ativos, independente da loja logada
        self.fields['produtos_bloqueados'].queryset = Produto.objects.filter(ativo=True).order_by('nome')

        # Apenas ADMINISTRADOR pode editar pode_vender_iphone
        if user and 'pode_vender_iphone' in self.fields:
            if not user.is_superuser and not user.groups.filter(name='ADMINISTRADOR').exists():
                self.fields['pode_vender_iphone'].disabled = True
                self.fields['pode_vender_iphone'].widget.attrs['readonly'] = True
                self.fields['pode_vender_iphone'].help_text = 'Apenas administradores podem alterar esta configuração.'

    def clean_credfacil(self):
        if self.instance.pk and 'credfacil' not in self.data:
            return self.instance.credfacil
        return self.cleaned_data.get('credfacil', False)


    def save(self, commit=True):
        instance = super().save(commit=False)
        
        if not instance.loja:
            instance.loja = self.fields['loja'].initial
        if commit:
            instance.save()
            self.save_m2m()
        return instance
    


def campo_marcas_relatorio() -> forms.ModelMultipleChoiceField:
    return forms.ModelMultipleChoiceField(
        queryset=Marca.objects.order_by('nome'),
        label='Marcas',
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )


def campo_iphone_relatorio() -> forms.TypedChoiceField:
    return forms.TypedChoiceField(
        label='iPhone',
        required=False,
        choices=[
            ('', 'Todos'),
            ('True', 'Somente iPhone'),
            ('False', 'Sem iPhone'),
        ],
        coerce=lambda v: None if v == '' else (v == 'True'),
        widget=forms.Select(attrs={'class': 'form-control'})
    )


class RelatorioVendasForm(forms.Form):
    data_inicial = forms.DateField(
        label='Data Inicial',
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'})
    )
    data_final = forms.DateField(
        label='Data Final',
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'})
    )
    produtos = forms.ModelMultipleChoiceField(
        queryset=Produto.objects.filter(ativo=True),
        label='Produtos',
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    marcas = campo_marcas_relatorio()
    iphone = campo_iphone_relatorio()
    cliente = forms.ModelMultipleChoiceField(
        queryset=Cliente.objects.all(),
        label='Clientes',
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    vendedores = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        label='Vendedores',
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    analise_serasa = forms.MultipleChoiceField(
        label='Resultado Serasa',
        required=False,
        choices=[
            ('True', 'Positiva'),
            ('False', 'Negativa'),
        ],
    )
    parcelas = forms.MultipleChoiceField(
        label='Número de Parcelas',
        required=False,
        choices=[],  # serão preenchidas em __init__
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    lojas = forms.ModelMultipleChoiceField(
        queryset=Loja.objects.all(),
        label='Lojas',
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    analise_online = forms.TypedChoiceField(
        label='Análise Online',
        required=False,
        choices=[
            ('', '---------'),
            ('True', 'Sim'),
            ('False', 'Não'),
        ],
        coerce=lambda v: None if v == '' else (v == 'True'),
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    comodato = forms.TypedChoiceField(
        label='Aparelho de comodato',
        required=False,
        choices=[
            ('', 'Todos'),
            ('True', 'Sim'),
            ('False', 'Não'),
        ],
        coerce=lambda v: None if v == '' else (v == 'True'),
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    
    
    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        user = kwargs.pop('user', None)
        loja = normalize_loja(loja)
        super().__init__(*args, **kwargs)
        if loja:
            self.fields['produtos'].queryset = loja.produtos_permitidos_qs(require_stock=False)
            self.fields['cliente'].queryset = Cliente.objects.filter(loja=loja)
            self.fields['vendedores'].queryset = User.objects.filter(loja=loja)
            if user and not user.has_perm('vendas.can_view_all_stores'):
                self.fields['lojas'].queryset = Loja.objects.filter(pk=loja.pk)
            else:
                self.fields['lojas'].queryset = Loja.objects.all()
            self.fields['lojas'].initial = loja
            
        parcelas_qs = (
            AnaliseCreditoCliente.objects
            .order_by('numero_parcelas')
            .values_list('numero_parcelas', flat=True)
            .distinct()
        )
        self.fields['parcelas'].choices = [
            (num, str(num)) for num in parcelas_qs
        ]


class RelatorioSolicitacoesForm(forms.Form):
    data_inicial = forms.DateField(
        label='Data Inicial',
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'})
    )
    data_final = forms.DateField(
        label='Data Final',
        required=False,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'})
    )

    produtos = forms.ModelMultipleChoiceField(
        label='Produtos',
        queryset=Produto.objects.filter(ativo=True),
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    marcas = campo_marcas_relatorio()
    iphone = campo_iphone_relatorio()
    cliente = forms.ModelMultipleChoiceField(
        label='Clientes',
        queryset=Cliente.objects.all(),
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    vendedores = forms.ModelMultipleChoiceField(
        label='Vendedores',
        queryset=User.objects.all(),
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    lojas = forms.ModelMultipleChoiceField(
        label='Lojas',
        queryset=Loja.objects.all(),
        required=False,
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )

    status_solicitacao = forms.MultipleChoiceField(
        label='Status da Solicitação',
        required=False,
        choices=[],  # serão preenchidas em __init__
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    parcelas = forms.MultipleChoiceField(
        label='Número de Parcelas',
        required=False,
        choices=[],  # serão preenchidas em __init__
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    analise_serasa = forms.MultipleChoiceField(
        label='Resultado Serasa',
        required=False,
        choices=[
            ('True', 'Positiva'),
            ('False', 'Negativa'),
        ],
        widget=Select2MultipleWidget(attrs={'class': 'form-control'})
    )
    venda_realizada = forms.TypedChoiceField(
        label='Venda Realizada',
        required=False,
        choices=[
            ('', '---------'),
            ('True', 'Sim'),
            ('False', 'Não'),
        ],
        coerce=lambda v: None if v == '' else (v == 'True'),
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    analise_online = forms.TypedChoiceField(
        label='Análise Online',
        required=False,
        choices=[
            ('', '---------'),
            ('True', 'Sim'),
            ('False', 'Não'),
        ],
        coerce=lambda v: None if v == '' else (v == 'True'),
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    comodato = forms.TypedChoiceField(
        label='Aparelho de comodato',
        required=False,
        choices=[
            ('', 'Todos'),
            ('True', 'Sim'),
            ('False', 'Não'),
        ],
        coerce=lambda v: None if v == '' else (v == 'True'),
        widget=forms.Select(attrs={'class': 'form-control'})
    )

    def __init__(self, *args, **kwargs):
        loja = kwargs.pop('loja', None)
        user = kwargs.pop('user', None)
        loja = normalize_loja(loja)
        super().__init__(*args, **kwargs)

        # Se houver loja no contexto, limitamos alguns querysets
        if loja:
            self.fields['produtos'].queryset   = loja.produtos_permitidos_qs(require_stock=False)
            self.fields['cliente'].queryset    = Cliente.objects.filter(loja=loja)
            self.fields['vendedores'].queryset = User.objects.filter(loja=loja)
            if user and not user.has_perm('vendas.can_view_all_stores'):
                self.fields['lojas'].queryset = Loja.objects.filter(pk=loja.pk)
            self.fields['lojas'].initial       = [loja]

        # Carrega escolhas de status diretamente do modelo AnaliseCredito
        self.fields['status_solicitacao'].choices = [
            (code, label) for code, label in AnaliseCreditoCliente.STATUS_CHOICES
        ]

        # Carrega escolhas de parcelas a partir dos valores distintos no banco
        parcelas_qs = (
            AnaliseCreditoCliente.objects
            .order_by('numero_parcelas')
            .values_list('numero_parcelas', flat=True)
            .distinct()
        )
        self.fields['parcelas'].choices = [
            (num, str(num)) for num in parcelas_qs
        ]


# vendas/forms.py
from django.core.validators import RegexValidator

class ClienteConsultaForm(forms.Form):
    cpf = forms.CharField(
        label="CPF",
        max_length=14,
        validators=[
            RegexValidator(
                regex=r'^\d{3}\.\d{3}\.\d{3}\-\d{2}$|^\d{11}$',
                message="Informe um CPF válido (somente números ou formatado)."
            )
        ],
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '000.000.000-00'
        })
    )
    date_of_birth = forms.DateField(
        label="Data de Nascimento",
        widget=forms.DateInput(attrs={
            'type': 'date',
            'class': 'form-control'
        })
    )

class ContatoForm(forms.ModelForm):
    data = forms.DateField(
        input_formats=['%d/%m/%Y', '%Y-%m-%d'],
        widget=forms.DateInput(
            format='%Y-%m-%d',
            attrs={'class': 'form-control', 'type': 'date'}
        )
    )

    class Meta:
        model = Contato
        fields = ['data', 'observacao']
        widgets = {
            'observacao': forms.Textarea(
                attrs={'class': 'form-control', 'rows': 3}
            ),
        }


class PreAnaliseRapidaConsultaSerasaForm(forms.ModelForm):
    """Analista anexa a consulta Serasa ainda na análise rápida."""

    class Meta:
        model = PreAnaliseRapida
        fields = ['consulta_serasa']
        widgets = {
            'consulta_serasa': forms.FileInput(attrs={
                'class': 'form-control',
                'accept': '.pdf,.jpg,.jpeg,.png,.webp',
            }),
        }
        labels = {'consulta_serasa': 'Consulta Serasa'}

    def clean_consulta_serasa(self):
        arquivo = self.cleaned_data.get('consulta_serasa')
        if not arquivo:
            raise forms.ValidationError('Selecione o arquivo da consulta Serasa.')
        return arquivo
