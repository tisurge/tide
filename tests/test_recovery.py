"""Generation constraints are immutable at publication; no model recovery loop."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from tide.core.settings import DEFAULTS
from tide.recommendation.quality.preference_policy import PolicyChanged, digest
from tide.recommendation.quality.publication import checked_publish

class PublicationRecoveryTests(unittest.TestCase):
    def test_publication_does_not_call_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy={'version':'v','rules':[],'configKey':digest(DEFAULTS['recommendationPreferences'])}
            store=SimpleNamespace(settings_directory=Path(tmp),state=lambda:{'preferencePolicies':{'scope':policy}},publish=Mock(return_value={'cards':[]}))
            model=Mock(side_effect=AssertionError('No online reviewer'))
            checked_publish(store,'batch',{'candidates':[]},policy,model,{},[],'scope')
            model.assert_not_called();store.publish.assert_called_once()

    def test_changed_configuration_requires_regeneration_without_judging_old_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy={'version':'new','rules':[],'configKey':digest(DEFAULTS['recommendationPreferences'])}
            store=SimpleNamespace(settings_directory=Path(tmp),state=lambda:{'preferencePolicies':{'scope':policy}},publish=Mock())
            model=Mock()
            with self.assertRaises(PolicyChanged):
                previous = {**policy, 'version':'old',
                            'configKey':digest({'prefer':[], 'less':[], 'exclude':['games']})}
                checked_publish(store,'batch',{'candidates':[]},previous,model,{},[],'scope')
            model.assert_not_called();store.publish.assert_not_called()
