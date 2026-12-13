"""Cada perfil é exercitado em processo novo, com credenciais e APIs sintéticas."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOT = """
import tests
import secrets_config as settings
settings.PERFIS = {
 'FARMA': {'SEGMENTO':'FARMA', 'WENI_API_TOKEN':'WENI_FARMA_TEST', 'FARMALIDER_API_TOKEN':'API_TEST', 'GOOGLE_SPREADSHEET_ID':'D_FARMA', 'GOOGLE_OPERATIONS_SPREADSHEET_ID':'O_FARMA', 'GOOGLE_HISTORY_SPREADSHEET_ID':'H_FARMA'},
 'PET': {'SEGMENTO':'PET', 'WENI_API_TOKEN':'WENI_PET_TEST', 'FARMALIDER_API_TOKEN':'API_TEST', 'GOOGLE_SPREADSHEET_ID':'D_PET', 'GOOGLE_OPERATIONS_SPREADSHEET_ID':'O_PET', 'GOOGLE_HISTORY_SPREADSHEET_ID':'H_PET'}
}
"""


class RuntimeProfileTests(unittest.TestCase):
    def invoke(self, profile, code):
        result = subprocess.run(
            [sys.executable, "-c", BOOT + code],
            cwd=ROOT,
            env={**os.environ, "NEXOFLOW_PERFIL": profile},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result.stdout

    def test_both_profiles_route_credentials_paths_and_order_scope(self):
        for profile in ("FARMA", "PET"):
            with self.subTest(profile=profile):
                data = json.loads(
                    self.invoke(
                        profile,
                        """
import json
from project_paths import load_private_settings
from runtime_profile import scoped_path, last_purchase_field
from config import LOG_DIR
from product_scope import pharmacy_items
from farmalider_client import FarmaliderClient
from recompra_profiles import PetRecompraClient
s=load_private_settings(); farm=FarmaliderClient('API_TEST')
print(json.dumps({'token':s.WENI_API_TOKEN, 'sheet':s.GOOGLE_SPREADSHEET_ID,
 'log':str(LOG_DIR).replace(chr(92),'/'), 'import':str(scoped_path('importacoes')).replace(chr(92),'/'),
 'field':last_purchase_field(), 'retained':len(pharmacy_items([{'produto_nome':'Ração para cães'}])), 'pet_client':isinstance(farm,PetRecompraClient)}))
farm.close()
""",
                    )
                )
                self.assertEqual(data["token"], "WENI_" + profile + "_TEST")
                self.assertEqual(data["sheet"], "D_" + profile)
                self.assertEqual(data["pet_client"], profile == "PET")
                self.assertEqual(data["retained"], int(profile == "PET"))
                self.assertEqual(
                    data["field"],
                    "compra_recente" if profile == "PET" else "ultima_compra",
                )
                self.assertEqual(data["log"].endswith("/logs/PET"), profile == "PET")
                self.assertEqual(
                    data["import"],
                    "importacoes/PET" if profile == "PET" else "importacoes",
                )

    def test_pet_blocks_wrong_sheet_map_before_external_writes(self):
        self.invoke(
            "PET",
            """
from runtime_profile import validate_sheet_destinations
validate_sheet_destinations('D_PET','O_PET','H_PET')
for ids in [('D_PET','O_FARMA','H_PET'),('D_FARMA','O_PET','H_PET')]:
 try: validate_sheet_destinations(*ids)
 except ValueError: pass
 else: raise AssertionError('Mistura de planilhas aceita')
""",
        )

    def test_recompra_expiry_in_weni_and_delivery_uses_local_day_and_active_group(self):
        for profile in ("FARMA", "PET"):
            with self.subTest(profile=profile):
                self.invoke(
                    profile,
                    """
from datetime import date, timedelta
from delivery_tickets import _order_plan
from recompra import DAY_EXPRESSION, FLOW, GROUP
from runtime_profile import recompra_days, recompra_group, segment
from weni_update import _build_contact_plan

groups = {
    "FARMA": {"uuid": "g-farma", "name": "Recompra FarmaLíder"},
    "PET": {"uuid": "g-pet", "name": "Recompra Pets Líder"},
}
active = groups[segment()]
days = 30 if segment() == "PET" else 25
assert (recompra_group(), recompra_days()) == (active["name"], days)
assert GROUP == active["name"] and FLOW == f"{GROUP} D+{days}"
assert f"D{days}_OK" in DAY_EXPRESSION
cutoff = "2026-12-02T02:59:59Z"  # 01/12 às 23:59:59 em Belém
def check(fields, remove, extra_groups=()):
    contact = {
        "uuid": "contato-sintetico",
        "groups": [*groups.values(), *extra_groups],
        "fields": fields,
    }
    expected = [("remove", active["uuid"], active["name"])] if remove else []
    weni = _build_contact_plan(
        contact, context_messages=[], candidate_message_ids=set(), farm_client=None,
        opt_out_group_name="Opt-Out LGPD", opt_out_group_uuid="g-out", captured_at=cutoff,
    )
    delivery = _order_plan(contact, (None, []), None, cutoff, set())
    for source, plan in (("Weni", weni), ("Delivery", delivery)):
        actions = [(a.action, a.group, a.group_name) for a in plan.group_actions]
        assert actions == expected, (source, fields, actions, expected)

for age in (-1, 7, 25, 26, 29, 30, 31):
    reference = date(2026, 12, 1) - timedelta(days=age)
    check({"pedido_data": reference.isoformat() + "T08:00:00-03:00"}, age > days)
check({}, False)
check({"pedido_data": "inválida"}, False)
check({"pedido_status": "3"}, True)
check({"pedido_forma_pagamento": "0"}, True)
check({"opt_in_marketing": "Não"}, True)
check({"marketing_opt_in": "recusado", "opt_in_marketing": "Sim"}, segment() == "FARMA")
check({"opt_in_marketing": "Sim"}, True, [{"uuid": "out", "name": "Opt-Out Marketing"}])
""",
                )

    def test_pet_recompra_refusal_is_rechecked_before_removing_only_pet(self):
        self.invoke(
            "PET",
            """
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock
from delivery_tickets import _order_plan
from weni_update import _build_contact_plan, _execute_contact_plan, _prepare_frozen_plan_for_apply

cutoff = "2026-12-01T13:00:00-03:00"
contact = {
    "uuid": "contato-sintetico",
    "groups": [{"name": "Recompra Pets Líder", "uuid": "g-pet"}],
    "fields": {"pedido_data": "2026-11-30T12:00:00-03:00", "opt_in_marketing": "Não"},
}
weni = _build_contact_plan(
    contact, context_messages=[], candidate_message_ids=set(), farm_client=None,
    opt_out_group_name="Opt-Out LGPD", opt_out_group_uuid="g-out", captured_at=cutoff,
)
delivery = _order_plan(contact, (None, []), None, cutoff, set())
def prepare(plan, current):
    return _prepare_frozen_plan_for_apply(
        plan, current, opt_in_group_name="", opt_in_group_uuid="",
        opt_out_group_name="", opt_out_group_uuid="",
    )
for plan in (weni, delivery):
    assert plan.guards.get("opt_in_marketing") == "Não", plan.guards
    changed = deepcopy(contact)
    changed["fields"]["opt_in_marketing"] = "Sim"
    assert prepare(plan, changed)[0] is None
    changed = deepcopy(contact)
    changed["fields"]["pedido_data"] = cutoff
    assert prepare(plan, changed)[0] is None
    changed = deepcopy(contact)
    changed["groups"][0]["uuid"] = "g-pet-novo"
    assert prepare(plan, changed)[0] is None
    changed = deepcopy(contact)
    changed["groups"][0]["name"] = "Recompra FarmaLíder"
    assert prepare(plan, changed)[0] is None
    old_action = replace(plan.group_actions[0], group="g-farma", group_name="Recompra FarmaLíder")
    legacy = replace(plan, group_actions=[old_action])
    legacy_contact = dict(contact, groups=[{"name": old_action.group_name, "uuid": old_action.group}])
    assert prepare(legacy, legacy_contact)[0] is None
    ready, conflict = prepare(plan, contact)
    assert not conflict, conflict
    client = Mock()
    _execute_contact_plan(client, ready)
    client.contact_group_action.assert_called_once_with(
        contact["uuid"], action="remove", group="g-pet"
    )
    removed = dict(contact, groups=[])
    assert prepare(plan, removed)[0].group_actions == []
""",
        )

    def test_explicit_storage_is_available_in_each_profile_without_remote_map(self):
        for profile in ("FARMA", "PET"):
            self.invoke(
                profile,
                """
from sheets_storage import configured_storage
from runtime_profile import segment
layout = configured_storage('D_' + segment())
assert layout.operations == 'O_' + segment()
assert layout.history == 'H_' + segment()
""",
            )

    def test_pet_token_wrong_org_is_blocked_before_contact_request(self):
        self.invoke(
            "PET",
            """
from unittest.mock import Mock
from weni_client import WeniClient, WeniError
c=WeniClient('PET_TEST'); response=Mock(); response.status_code=200; response.json.return_value={'name':'Delivery FarmaLíder'}
c.session.request=Mock(return_value=response)
try: list(c.iter_contacts())
except WeniError: pass
else: raise AssertionError('Projeto errado aceito')
assert c.session.request.call_count==1
assert c.session.request.call_args.args[1].endswith('/org.json')
c.close()
""",
        )

    def test_pet_weni_purchase_preserves_pet_and_uses_compra_recente(self):
        self.invoke(
            "PET",
            """
from tests.test_recompra import fixture, NOW
from weni_update import ContactUpdatePlan, _apply_purchase_candidate, _set_field_if_changed, audit_plans, UpdateStats, write_review_snapshot, load_review_snapshot, PlanAuditError
from analytics import normalize_contact
from pathlib import Path
from tempfile import TemporaryDirectory
c,o,items=fixture(2); items[0]['produto_nome']='Ração para cães'
p=ContactUpdatePlan(c['uuid'])
assert _apply_purchase_candidate(p,c,farm_client=None,captured_at=NOW.isoformat(),resolved_order=(o,items))
assert 'compra_recente' in p.fields and 'ultima_compra' not in p.fields
assert not p.order_has_animal_products
_set_field_if_changed(p,{},'maior_de_18_anos','Sim')
assert 'maior_de_18_anos' not in p.fields
_set_field_if_changed(p,{},'opt_in_lgpd','recusado')
assert p.fields['opt_in_lgpd']=='Não'
c['fields'].update(compra_recente='2026-10-07T10:00:00', opt_in_marketing='Não')
row=normalize_contact(c,NOW.isoformat())
assert row['ultima_compra']==c['fields']['compra_recente']
with TemporaryDirectory() as temp:
 import json
 path=Path(temp)/'r.json'
 path.write_text(json.dumps({'schema_version':1,'segment':'FARMA'}))
 try: load_review_snapshot(full=False,json_path=path)
 except PlanAuditError: pass
 else: raise AssertionError('Revisão FARMA aceita no PET')
""",
        )

    def test_pet_analytics_writes_pet_orders_and_items_idempotently(self):
        self.invoke(
            "PET",
            "\nfrom tests.test_pharmacy_scope import fixture,store_fixture\nfrom pharmacy_scope import filter_pharmacy_order\norder,items,_=fixture(pet_only=True)\nfiltered,retained=filter_pharmacy_order(order,items)\nassert filtered is not None and retained==items\nstore=store_fixture()\nr,i=store.upsert_pharmacy_orders([order],items)\nassert len(r.final_records)==1 and len(i.final_records)==1\nassert 'Ração' in i.final_records[0]['produto_nome']\nr2,i2=store.upsert_pharmacy_orders([order],items)\nassert len(r2.final_records)==1 and len(i2.final_records)==1\n",
        )

    def test_pet_planilhas_real_resolution_review_and_apply(self):
        self.invoke(
            "PET",
            "\nfrom tests.test_delivery_tickets import DeliveryTicketsTests, contact\nfrom delivery_tickets import write_delivery_review,apply_delivery_review\nfrom pathlib import Path\nfrom tempfile import TemporaryDirectory\nfrom unittest.mock import Mock\nfrom weni_update import REQUIRED_ORDER_FIELDS\ncase=DeliveryTicketsTests()\nplans,delivery=case.reconcile()\ndelivery['target']='weni'\nassert plans and plans[0].purchase_confirmed\nwith TemporaryDirectory() as temp:\n path=Path(temp)/'review.json';write_delivery_review(plans,delivery,path)\n import json\n assert json.loads(path.read_text(encoding='utf-8'))['segment']=='PET'\n w=Mock();live=contact();w.get_contact.side_effect=lambda **kwargs:live\n w.list_fields.return_value=[{'key':key,'value_type':'text'} for key in REQUIRED_ORDER_FIELDS]\n w.update_contact_fields.side_effect=lambda uid,fields:live['fields'].update(fields)\n result=apply_delivery_review(path,w,target='weni')\n assert result['contacts_accepted']==1 and result['conflicts']==0\n assert w.update_contact_fields.call_count==1\n",
        )

    def test_both_profiles_fallback_feeds_weni_and_analytics_without_extra_order_get(
        self,
    ):
        code = """
from unittest.mock import patch
from analytics import normalize_contact
from farmalider_client import FarmaliderClient,FarmaliderError
from main import FarmaliderSettings,validate_contacts,build_orders
from runtime_profile import segment
from tests.test_farmalider_customers import CPF,customer_snapshot
from tests.test_pharmacy_scope import store_fixture
from weni_update import _build_contact_plan,REQUIRED_ORDER_FIELDS,audit_plans
payload=customer_snapshot()
payload['ultimoPedido']['segmento']=segment()
contact={'uuid':'10000000-0000-0000-0000-000000000001','name':'😊','fields':{'cpf':CPF},'urns':['whatsapp:5591987654321'],'groups':[]}
now='2026-10-08T10:00:00-03:00'
settings.FARMALIDER_CUSTOMER_DIRECTORY_MODE='on'
farm=FarmaliderClient('API_TEST',use_hml=True)
def respond(path,**kwargs):
 if '/clientes/' in path: raise FarmaliderError('Listagem indisponível sintética')
 if '/cliente/cpf/' in path: return payload
 raise AssertionError('Pedido completo não deve gerar consulta adicional')
with patch.object(farm,'_request_json',side_effect=respond) as get:
 rows=[normalize_contact(contact,now)]
 responses,statuses={},{}
 validate_contacts(rows,farm_client=farm,farm_settings=FarmaliderSettings(True,'API_TEST',False),sync_time=now,cliente_responses_by_cpf=responses,cliente_lookup_status_by_cpf=statuses)
 orders,items,_=build_orders([contact],rows_by_uuid={rows[0]['contact_uuid']:rows[0]},farm_client=farm,sync_time=now,cliente_responses_by_cpf=responses,cliente_lookup_status_by_cpf=statuses)
 assert len(orders)==1 and orders[0]['status_confirmacao']=='CONFIRMADO_API' and len(items)==1
 plan=_build_contact_plan(contact,context_messages=[],candidate_message_ids=set(),farm_client=farm,opt_out_group_name='',opt_out_group_uuid='',captured_at=now,available_weni_fields=REQUIRED_ORDER_FIELDS)
 assert plan.order_validated and plan.fields['pedido_id']=='8'
 audit_plans([plan],opt_out_group_available=True)
 store=store_fixture()
 result,item_result=store.upsert_pharmacy_orders(orders,items)
 assert len(result.final_records)==1 and len(item_result.final_records)==1
 assert get.call_count==2
 assert not farm.use_hml
farm.close()
"""
        for profile in ("FARMA", "PET"):
            with self.subTest(profile=profile):
                self.invoke(profile, code)

    def test_both_segments_discover_review_create_and_deliver_history_without_network(
        self,
    ):
        code = """
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
from datetime import UTC,datetime
from farmalider_client import FarmaliderClient
from runtime_profile import segment
from tests.test_farmalider_customers import customer_snapshot
from weni_update import run_update,UpdateWindow,REQUIRED_ORDER_FIELDS,REQUIRED_MULTICHANNEL_FIELDS
from customer_observations import history_rows,acknowledge
payload=customer_snapshot()
payload['ultimoPedido']['segmento']=segment()
settings.FARMALIDER_CUSTOMER_DIRECTORY_MODE='on'
contacts=[]
w=Mock();w.list_contacts.side_effect=lambda **kwargs:list(contacts)
w.list_fields.return_value=[{'key':k} for k in REQUIRED_ORDER_FIELDS | REQUIRED_MULTICHANNEL_FIELDS | {'cpf','email','origem_contato','genero','idade','cep','cidade','estado','bairro'}]
w.list_groups.return_value=[];w.list_messages.return_value=[];w.get_contact.return_value=None
def create(**kwargs):
 c={'uuid':'new-1',**kwargs};contacts.append(c);return c
w.create_contact.side_effect=create
def farm():
 f=FarmaliderClient('API_TEST');f._request_json=Mock(return_value=[payload]);return f
cutoff=datetime(2026,10,29,10,tzinfo=UTC)
with TemporaryDirectory() as temp,patch('weni_update.WeniClient',return_value=w),patch('weni_update._open_farmalider',side_effect=farm),patch('weni_update._load_state',return_value={}),patch('weni_update._save_state'),patch('weni_update._append_audit'),patch('weni_update.resolve_window',return_value=UpdateWindow(started_at=cutoff,after=None,full=False)):
 review=Path(temp)/'review.json'
 stats=run_update(apply=False,review_out=review)
 assert stats.plans_with_changes==1
 w.create_contact.assert_not_called()
 stats=run_update(apply=True,require_review=review)
 assert stats.contacts_created==1 and stats.contacts_failed==0
 assert w.create_contact.call_count==1
 stats=run_update(apply=True,require_review=review)
 assert stats.contacts_created==0 and w.create_contact.call_count==1
 orders,items,receipts=history_rows(contacts,[],captured_at=cutoff.isoformat())
 assert len(orders)==1 and len(items)==1 and orders[0]['contact_uuid']=='new-1'
 assert orders[0]['origem_pedido']=='FARMALIDER_HISTORICO_OBSERVADO'
 acknowledge(receipts)
 assert not history_rows(contacts,[],captured_at=cutoff.isoformat())[0]
 assert not w.contact_group_action.called
"""
        for profile in ("FARMA", "PET"):
            with self.subTest(profile=profile):
                self.invoke(profile, code)

    def test_pet_directory_outage_stays_pending_without_reloading_base_per_contact(
        self,
    ):
        self.invoke(
            "PET",
            """
from unittest.mock import patch
from farmalider_client import FarmaliderClient,FarmaliderError
farm=FarmaliderClient('API_TEST')
with patch.object(farm,'get_clientes_segmento',side_effect=FarmaliderError('Timeout sintético')) as load, patch.object(farm,'_request_json',side_effect=FarmaliderError('Consulta individual indisponível')) as individual:
 for cpf in ('52998224725','11111111111'):
  try: farm.get_cliente_by_cpf(cpf)
  except FarmaliderError: pass
  else: raise AssertionError('Ausência de base tratada como cadastro válido')
 assert load.call_count==1
 farm.reset_execution_reads()
 try: farm.get_cliente_by_cpf('52998224725')
 except FarmaliderError: pass
 assert load.call_count==2
farm.close()
""",
        )

    def test_pet_noturno_keeps_profile_specific_report_and_failure_code(self):
        self.invoke(
            "PET",
            "\nfrom tempfile import TemporaryDirectory\nfrom pathlib import Path\nfrom run_noturno import execute\nwith TemporaryDirectory() as temp:\n root=Path(temp)\n def fail(arguments,**kwargs):return 3\n assert execute(root,runner=fail)==3\n assert len(list((root/'logs'/'PET'/'noturno').glob('*/resultado.json')))==1\n assert not (root/'logs'/'noturno').exists()\n",
        )
