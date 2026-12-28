#property strict
#include <Trade/Trade.mqh>

//--- CANDADO: copiar este bloque tal cual. mt5-instalar rechaza el EA si falta o cambia.
input bool PermitirDineroReal = false; // Solo lo cambia la persona, a mano, en el terminal

bool CandadoDemo()
{
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO || PermitirDineroReal)
      return true;
   Alert("Cuenta que no es demo: el EA no arranca sin PermitirDineroReal");
   return false;
}
//--- FIN CANDADO

int OnInit()
{
   if(!CandadoDemo()) return INIT_FAILED;
   return INIT_SUCCEEDED;
}

void OnTick()
{
   // Decidir solo al abrir una vela nueva, con las velas ya cerradas (índice 1 en adelante).
}
