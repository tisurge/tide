"""CLI language is resolved before argparse prints help or validation errors."""
import argparse
import sys
from pathlib import Path
from tide.core.settings import SettingsStore, data_directory
from tide.core.language import LanguageStore, locale_language
from tide.app.localization import text, error

def preferred(argv=None):
    # CLI chrome is always English; recommendation language is resolved separately.
    return 'en'

class Parser(argparse.ArgumentParser):
    language='en'
    def __init__(self,*args,**kwargs):
        if 'description' in kwargs:kwargs['description']=text(kwargs['description'],self.language)
        super().__init__(*args,**kwargs)
    def add_argument(self,*args,**kwargs):
        if 'help' in kwargs:kwargs['help']=text(kwargs['help'],self.language)
        return super().add_argument(*args,**kwargs)
    def add_subparsers(self,**kwargs):
        action=super().add_subparsers(**kwargs)
        original=action.add_parser
        def add_parser(name,**options):
            if 'help' in options:options['help']=text(options['help'],self.language)
            return original(name,**options)
        action.add_parser=add_parser
        return action
    def error(self,message):return super().error(error(message,self.language))
